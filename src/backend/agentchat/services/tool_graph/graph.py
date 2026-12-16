"""MCP 工具调用的 LangGraph 编排图：风险分级 → 人工确认 → 执行 → 重试/降级。

图结构：
    START → prepare → assess ─(high)→ confirm ─(approve)→ execute ─(fail)→ retry → execute
                              └(low/medium)→ execute           └(reject)→ cancel
    execute ─(success)→ finalize；失败且超过重试上限 → degrade

依赖全部通过构造参数注入（execute/assess），方便单测和替换真实 MCP 执行器。
"""

import uuid
from typing import Any, Awaitable, Callable, Dict, Optional, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from agentchat.services.tool_graph.risk import assess_risk

CANCELLED_MESSAGE = "已取消执行：该操作需要人工确认，审批未通过。"
FAILED_MESSAGE = "工具执行失败，已重试 {attempts} 次仍未成功。"


class ToolCallState(TypedDict, total=False):
    tool_name: str
    arguments: Dict[str, Any]
    method: str
    risk: Dict[str, Any]
    decision: str
    attempts: int
    result: Dict[str, Any]
    executed: bool
    final_message: str


class ToolCallGraph:
    def __init__(self,
                 execute: Callable[[str, Dict[str, Any]], Awaitable[Dict[str, Any]]],
                 assess: Optional[Callable[..., Dict[str, Any]]] = None,
                 max_attempts: int = 1,
                 checkpointer=None):
        self.execute = execute
        self.assess = assess or assess_risk
        self.max_attempts = max_attempts
        # HITL 中断必须有 checkpointer；生产可换成 Redis/Postgres 版
        self.checkpointer = checkpointer or InMemorySaver()
        self.graph = self._build()

    def _prepare(self, state: ToolCallState) -> Dict[str, Any]:
        return {
            "tool_name": (state.get("tool_name") or "").strip(),
            "arguments": state.get("arguments") or {},
            "method": (state.get("method") or "").upper(),
            "attempts": state.get("attempts", 0),
            "executed": False,
        }

    def _assess(self, state: ToolCallState) -> Dict[str, Any]:
        return {"risk": self.assess(state["tool_name"], state.get("method"), state.get("arguments"))}

    def _confirm(self, state: ToolCallState) -> Dict[str, Any]:
        payload = {
            "tool_name": state["tool_name"],
            "arguments": state.get("arguments") or {},
            "method": state.get("method") or "",
            "risk": state.get("risk") or {},
        }
        decision = interrupt(payload)
        if isinstance(decision, dict):
            decision = decision.get("decision", "reject")
        return {"decision": str(decision or "reject").lower()}

    async def _execute(self, state: ToolCallState) -> Dict[str, Any]:
        attempts = state.get("attempts", 0) + 1
        result = await self.execute(state["tool_name"], state.get("arguments") or {})
        return {"attempts": attempts, "result": result, "executed": True}

    def _retry(self, state: ToolCallState) -> Dict[str, Any]:
        return {}

    def _degrade(self, state: ToolCallState) -> Dict[str, Any]:
        return {"final_message": FAILED_MESSAGE.format(attempts=state.get("attempts", 0))}

    def _cancel(self, state: ToolCallState) -> Dict[str, Any]:
        return {"final_message": CANCELLED_MESSAGE}

    def _finalize(self, state: ToolCallState) -> Dict[str, Any]:
        result = state.get("result") or {}
        text = _result_text(result)
        if result.get("isError"):
            return {"final_message": text or "工具返回错误。"}
        return {"final_message": text or "工具执行成功。"}

    def _route_after_assess(self, state: ToolCallState) -> str:
        return "confirm" if (state.get("risk") or {}).get("level") == "high" else "execute"

    def _route_after_confirm(self, state: ToolCallState) -> str:
        return "execute" if state.get("decision") == "approve" else "cancel"

    def _route_after_execute(self, state: ToolCallState) -> str:
        result = state.get("result") or {}
        succeeded = (not result.get("isError")) and bool(result.get("content"))
        if succeeded:
            return "finalize"
        if state.get("attempts", 0) <= self.max_attempts:
            return "retry"
        return "degrade"

    def _build(self):
        builder = StateGraph(ToolCallState)
        builder.add_node("prepare", self._prepare)
        builder.add_node("assess", self._assess)
        builder.add_node("confirm", self._confirm)
        builder.add_node("execute", self._execute)
        builder.add_node("retry", self._retry)
        builder.add_node("degrade", self._degrade)
        builder.add_node("cancel", self._cancel)
        builder.add_node("finalize", self._finalize)

        builder.add_edge(START, "prepare")
        builder.add_edge("prepare", "assess")
        builder.add_conditional_edges("assess", self._route_after_assess,
                                      {"confirm": "confirm", "execute": "execute"})
        builder.add_conditional_edges("confirm", self._route_after_confirm,
                                      {"execute": "execute", "cancel": "cancel"})
        builder.add_conditional_edges("execute", self._route_after_execute,
                                      {"finalize": "finalize", "retry": "retry", "degrade": "degrade"})
        builder.add_edge("retry", "execute")
        builder.add_edge("degrade", END)
        builder.add_edge("cancel", END)
        builder.add_edge("finalize", END)
        return builder.compile(checkpointer=self.checkpointer)

    async def ainvoke(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None,
                      method: Optional[str] = None, thread_id: Optional[str] = None) -> Dict[str, Any]:
        config = {"configurable": {"thread_id": thread_id or str(uuid.uuid4())}}
        return await self.graph.ainvoke({
            "tool_name": tool_name,
            "arguments": arguments or {},
            "method": method or "",
            "attempts": 0,
            "executed": False,
        }, config)

    async def aresume(self, thread_id: str, decision: str) -> Dict[str, Any]:
        from langgraph.types import Command

        config = {"configurable": {"thread_id": thread_id}}
        return await self.graph.ainvoke(Command(resume=decision), config)


def _result_text(result: Dict[str, Any]) -> str:
    parts = []
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(str(item.get("text", "")))
    return "\n".join(parts)
