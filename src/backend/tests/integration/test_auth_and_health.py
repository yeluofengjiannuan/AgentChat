"""集成测试：健康检查与鉴权。需要 AGENTCHAT_INTEGRATION=1。"""
import os

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("AGENTCHAT_INTEGRATION") != "1",
    reason="需要 AGENTCHAT_INTEGRATION=1，且测试后端运行在 7861",
)

BASE = os.getenv("AGENTCHAT_TEST_BASE_URL", "http://127.0.0.1:7861/api/v1")
ROOT = BASE.rsplit("/api/v1", 1)[0]


def test_health(client):
    response = client.get(f"{ROOT}/health")
    assert response.status_code == 200
    assert response.json() == {"status": "OK"}


def test_login_returns_token(client, token):
    assert token


def test_protected_endpoint_requires_token(client):
    response = client.get("/knowledge/select")
    assert response.status_code == 401


def test_protected_endpoint_with_token(client, auth_headers):
    response = client.get("/knowledge/select", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["status_code"] == 200
