"""工具调用编排图的路由测试：不连外部服务，用假执行器验证风险分级与中断。

覆盖：
- 低风险直接执行（不中断）；
- 高危工具触发 interrupt，payload 带风险原因；
- 批准后执行一次，拒绝后不执行；
- 执行失败自动重试一次，连续失败走降级；
- 风险规则本身（工具名 / HTTP 方法）。
"""
import asyncio

from agentchat.services.tool_graph import CANCELLED_MESSAGE, ToolCallGraph
from agentchat.services.tool_graph.risk import assess_risk


class FakeExecutor:
    def __init__(self, failures=0, result_text="ok"):
        self.calls = []
        self.failures = failures
        self.result_text = result_text

    async def __call__(self, tool_name, arguments):
        self.calls.append((tool_name, arguments))
        if len(self.calls) <= self.failures:
            return {"isError": True, "content": [{"type": "text", "text": "boom"}]}
        return {"isError": False, "content": [{"type": "text", "text": self.result_text}]}


def run(coro):
    return asyncio.run(coro)


def make_graph(executor, max_attempts=1):
    return ToolCallGraph(execute=executor, max_attempts=max_attempts)


def interrupt_payload(result):
    interrupts = result.get("__interrupt__") or ()
    assert interrupts, "期望出现人工确认中断"
    return interrupts[0].value


def test_low_risk_executes_without_interrupt():
    executor = FakeExecutor(result_text="晴，25 度")
    graph = make_graph(executor)

    result = run(graph.ainvoke("get_weather", {"city": "北京"}, method="GET"))

    assert "__interrupt__" not in result
    assert len(executor.calls) == 1
    assert result["final_message"] == "晴，25 度"
    assert result["executed"] is True


def test_high_risk_interrupts_with_reasons():
    executor = FakeExecutor()
    graph = make_graph(executor)

    result = run(graph.ainvoke("delete_user", {"user_id": "u1"}, method="DELETE",
                               thread_id="thread-high"))

    payload = interrupt_payload(result)
    assert payload["tool_name"] == "delete_user"
    assert payload["risk"]["level"] == "high"
    assert payload["risk"]["reasons"], "中断 payload 应说明为什么危险"
    assert executor.calls == [], "确认前不能执行"


def test_high_risk_approved_executes_once():
    executor = FakeExecutor(result_text="已删除")
    graph = make_graph(executor)

    first = run(graph.ainvoke("delete_user", {"user_id": "u1"}, method="DELETE",
                              thread_id="thread-approve"))
    interrupt_payload(first)

    result = run(graph.aresume("thread-approve", "approve"))

    assert len(executor.calls) == 1
    assert result["final_message"] == "已删除"


def test_high_risk_rejected_does_not_execute():
    executor = FakeExecutor()
    graph = make_graph(executor)

    run(graph.ainvoke("send_email", {"to": "a@b.com"}, method="POST", thread_id="thread-reject"))
    result = run(graph.aresume("thread-reject", "reject"))

    assert executor.calls == []
    assert result["final_message"] == CANCELLED_MESSAGE


def test_failure_retries_once_then_succeeds():
    executor = FakeExecutor(failures=1, result_text="重试后成功")
    graph = make_graph(executor)

    result = run(graph.ainvoke("get_weather", {"city": "上海"}, method="GET"))

    assert len(executor.calls) == 2, "应自动重试一次"
    assert result["final_message"] == "重试后成功"


def test_repeated_failure_degrades():
    executor = FakeExecutor(failures=10)
    graph = make_graph(executor)

    result = run(graph.ainvoke("get_weather", {"city": "上海"}, method="GET"))

    assert len(executor.calls) == 2, "1 次原始调用 + 1 次重试"
    assert "已重试 2 次" in result["final_message"]


def test_medium_risk_executes_without_interrupt():
    executor = FakeExecutor()
    graph = make_graph(executor)

    result = run(graph.ainvoke("create_order", {"sku": "x"}, method="POST"))

    assert "__interrupt__" not in result
    assert len(executor.calls) == 1


def test_risk_rules():
    assert assess_risk("get_weather", "GET")["level"] == "low"
    assert assess_risk("create_order", "POST")["level"] == "medium"
    assert assess_risk("delete_user", "DELETE")["level"] == "high"
    assert assess_risk("send_email", "POST")["level"] == "high"
    assert assess_risk("pay_invoice", "GET")["level"] == "high"
    assert assess_risk("query_balance", "PUT")["level"] == "high"
