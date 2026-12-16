"""工具调用守护服务：把 ToolCallGraph 包装成"可挂起/可恢复"的接口层。

- invoke：跑图；高危工具会停在人工确认，返回 pending_approval + 风险原因；
- approve：按 thread_id 恢复，approve 执行 / reject 取消；
- 待审批的图实例保存在内存（InMemorySaver 也是内存），进程重启会丢，属于开发版限制。
"""

import uuid
from typing import Any, Callable, Dict

from agentchat.services.tool_graph.graph import ToolCallGraph

MAX_PENDING = 100


class ToolGuardService:
    def __init__(self, executor_factory: Callable[[str], Callable[..., Any]]):
        # executor_factory(server_key) -> async (tool_name, arguments) -> MCP 结果
        self.executor_factory = executor_factory
        self._pending: Dict[str, ToolCallGraph] = {}

    async def invoke(self, server_key: str, tool_name: str,
                     arguments: Dict[str, Any] = None, method: str = "") -> Dict[str, Any]:
        graph = ToolCallGraph(execute=self.executor_factory(server_key), max_attempts=1)
        thread_id = str(uuid.uuid4())
        result = await graph.ainvoke(tool_name, arguments or {}, method, thread_id)

        if "__interrupt__" in result:
            payload = result["__interrupt__"][0].value
            if len(self._pending) >= MAX_PENDING:
                self._pending.pop(next(iter(self._pending)), None)
            self._pending[thread_id] = graph
            return {"status": "pending_approval", "thread_id": thread_id, **payload}

        return {
            "status": "completed",
            "thread_id": thread_id,
            "final_message": result.get("final_message", ""),
            "executed": bool(result.get("executed")),
            "attempts": result.get("attempts", 0),
        }

    async def approve(self, thread_id: str, decision: str = "approve") -> Dict[str, Any]:
        graph = self._pending.pop(thread_id, None)
        if graph is None:
            raise KeyError(thread_id)
        result = await graph.aresume(thread_id, decision)
        return {
            "status": "cancelled" if decision != "approve" else "completed",
            "thread_id": thread_id,
            "final_message": result.get("final_message", ""),
            "executed": bool(result.get("executed")),
        }


def _default_executor_factory(server_key: str):
    from agentchat.mcp_proxy.register_mcp import RegisterMcpService

    async def execute(tool_name: str, arguments: Dict[str, Any]):
        return await RegisterMcpService.call_tool(server_key, tool_name, arguments)

    return execute


tool_guard_service = ToolGuardService(_default_executor_factory)
