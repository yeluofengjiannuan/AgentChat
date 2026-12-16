"""工具调用守护接口：调用 → （高危）待审批 → 审批恢复。

POST /tool_guard/invoke   调用工具；高危返回 pending_approval + thread_id
POST /tool_guard/approve  按 thread_id 批准/拒绝
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from agentchat.api.responses.builder import resp_200
from agentchat.api.services.user import UserPayload, get_login_user
from agentchat.services.tool_graph.guard_service import tool_guard_service

router = APIRouter(tags=["ToolGuard"], prefix="/tool_guard")


class ToolInvokeReq(BaseModel):
    server_key: str = Field(..., description="注册 MCP 的 server key（/mcp/list 里的 id）")
    tool_name: str = Field(..., description="工具名")
    arguments: Dict[str, Any] = Field(default_factory=dict)
    method: str = Field(default="GET", description="HTTP 方法，用于风险分级")


class ToolApproveReq(BaseModel):
    thread_id: str = Field(..., description="invoke 返回的 thread_id")
    decision: str = Field(default="approve", description="approve 或 reject")


@router.post("/invoke", summary="调用工具（高危需审批）")
async def invoke_tool(req: ToolInvokeReq, login_user: UserPayload = Depends(get_login_user)):
    try:
        result = await tool_guard_service.invoke(
            server_key=req.server_key,
            tool_name=req.tool_name,
            arguments=req.arguments,
            method=req.method,
        )
        return resp_200(data=result)
    except Exception as err:
        raise HTTPException(status_code=500, detail=str(err))


@router.post("/approve", summary="审批并恢复工具调用")
async def approve_tool(req: ToolApproveReq, login_user: UserPayload = Depends(get_login_user)):
    if req.decision not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="decision 只能是 approve 或 reject")
    try:
        result = await tool_guard_service.approve(req.thread_id, req.decision)
        return resp_200(data=result)
    except KeyError:
        raise HTTPException(status_code=404, detail="审批不存在或已处理")
    except Exception as err:
        raise HTTPException(status_code=500, detail=str(err))
