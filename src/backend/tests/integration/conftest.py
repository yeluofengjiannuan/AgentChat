"""集成测试公共设施：针对独立测试环境（7861 + MySQL 3307 + Redis 6380）。

默认跳过；需要显式开启：

    $env:AGENTCHAT_INTEGRATION="1"
    .\\.venv\\Scripts\\pytest.exe tests\\integration -q
"""
import os

import httpx
import pytest

BASE_URL = os.getenv("AGENTCHAT_TEST_BASE_URL", "http://127.0.0.1:7861/api/v1")
ES_URL = os.getenv("AGENTCHAT_TEST_ES", "http://127.0.0.1:9200")
TEST_USER = os.getenv("AGENTCHAT_TEST_USER", "it-user")
TEST_PASSWORD = os.getenv("AGENTCHAT_TEST_PASSWORD", "123456")


@pytest.fixture(scope="session")
def client():
    with httpx.Client(base_url=BASE_URL, timeout=180) as http_client:
        yield http_client


@pytest.fixture(scope="session")
def token(client):
    """测试用户不存在时自动注册（幂等）。"""
    client.post(
        "/user/register",
        json={"user_name": TEST_USER, "user_email": "", "user_password": TEST_PASSWORD},
    )
    response = client.post(
        "/user/login",
        json={"user_name": TEST_USER, "user_password": TEST_PASSWORD},
    )
    data = response.json().get("data") or {} if response.status_code == 200 else {}
    access_token = data.get("access_token")
    if not access_token:
        pytest.skip(f"测试环境不可用（登录失败 {response.status_code}）：请确认 7861 后端已启动")
    # 登录响应会写入 cookie，清掉避免影响“无 token 应 401”的用例
    client.cookies.clear()
    return access_token


@pytest.fixture
def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}
