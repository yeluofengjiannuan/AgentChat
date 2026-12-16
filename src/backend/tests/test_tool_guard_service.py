"""工具守护服务测试：调用 → 待审批 → 批准/拒绝 的完整状态流转。"""
import asyncio

import pytest

from agentchat.services.tool_graph.guard_service import ToolGuardService


class FakeExecutor:
    def __init__(self, fail_times=0, result_text="ok"):
        self.calls = []
        self.fail_times = fail_times
        self.result_text = result_text

    async def __call__(self, tool_name, arguments):
        self.calls.append((tool_name, arguments))
        if len(self.calls) <= self.fail_times:
            return {"isError": True, "content": [{"type": "text", "text": "boom"}]}
        return {"isError": False, "content": [{"type": "text", "text": self.result_text}]}


def run(coro):
    return asyncio.run(coro)


def make_service(fail_times=0):
    executors = {}

    def factory(server_key):
        executors[server_key] = FakeExecutor(fail_times)
        return executors[server_key]

    return ToolGuardService(factory), executors


def test_low_risk_returns_completed():
    service, executors = make_service()

    result = run(service.invoke("server-1", "get_weather", {"city": "北京"}, "GET"))

    assert result["status"] == "completed"
    assert result["executed"] is True
    assert len(executors["server-1"].calls) == 1
    assert service._pending == {}


def test_high_risk_returns_pending_then_approve():
    service, executors = make_service()

    pending = run(service.invoke("server-1", "delete_user", {"id": "u1"}, "DELETE"))

    assert pending["status"] == "pending_approval"
    assert pending["risk"]["level"] == "high"
    assert pending["thread_id"] in service._pending
    assert executors["server-1"].calls == [], "审批前不能执行"

    result = run(service.approve(pending["thread_id"], "approve"))

    assert result["status"] == "completed"
    assert result["executed"] is True
    assert len(executors["server-1"].calls) == 1
    assert service._pending == {}


def test_reject_cancels_without_execution():
    service, executors = make_service()

    pending = run(service.invoke("server-1", "send_email", {"to": "a@b.com"}, "POST"))
    result = run(service.approve(pending["thread_id"], "reject"))

    assert result["status"] == "cancelled"
    assert executors["server-1"].calls == []
    assert "取消" in result["final_message"]


def test_unknown_thread_raises_keyerror():
    service, _ = make_service()

    with pytest.raises(KeyError):
        run(service.approve("not-exist", "approve"))


def test_approve_twice_does_not_execute_twice():
    service, executors = make_service()

    pending = run(service.invoke("server-1", "delete_user", {"id": "u1"}, "DELETE"))
    run(service.approve(pending["thread_id"], "approve"))

    with pytest.raises(KeyError):
        run(service.approve(pending["thread_id"], "approve"))
    assert len(executors["server-1"].calls) == 1


def test_failure_retries_then_completes():
    service, executors = make_service(fail_times=1)

    result = run(service.invoke("server-1", "get_weather", {"city": "上海"}, "GET"))

    assert result["status"] == "completed"
    assert len(executors["server-1"].calls) == 2
