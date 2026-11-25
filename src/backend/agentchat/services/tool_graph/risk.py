"""工具调用的风险分级规则。

原则：只看工具名和 HTTP 方法，规则简单可解释；分级结果会进入人工确认的中断 payload，
让审批人知道"为什么危险"。
"""

from typing import Any, Dict, List, Optional

# 工具名里出现这些词，视为高危（写/删/资金/授权类操作）
HIGH_RISK_NAME_PATTERNS = (
    "send", "delete", "remove", "drop", "reset",
    "pay", "refund", "grant", "revoke", "cancel",
)

# 这些 HTTP 方法直接执行可能不可逆
HIGH_RISK_HTTP_METHODS = {"DELETE", "PUT", "PATCH"}
MEDIUM_RISK_HTTP_METHODS = {"POST"}


def assess_risk(tool_name: str, method: Optional[str] = None,
                arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """返回 {"level": "high|medium|low", "reasons": [...]}。

    - 工具名命中高危词，或 HTTP 方法为 DELETE/PUT/PATCH → high；
    - 其余 POST → medium；
    - GET 及未知方法 → low。
    """
    reasons: List[str] = []
    name = (tool_name or "").lower()
    for pattern in HIGH_RISK_NAME_PATTERNS:
        if pattern in name:
            reasons.append(f"工具名包含「{pattern}」")
            break

    http_method = (method or "").upper()
    if http_method in HIGH_RISK_HTTP_METHODS:
        reasons.append(f"HTTP 方法为 {http_method}")

    if reasons:
        level = "high"
    elif http_method in MEDIUM_RISK_HTTP_METHODS:
        level = "medium"
        reasons.append(f"HTTP 方法为 {http_method}（写操作）")
    else:
        level = "low"

    return {"level": level, "reasons": reasons}
