"""集成测试：知识库全链路（建库 → 上传 → 解析入库 → 检索 → 删除清理）。

需要 AGENTCHAT_INTEGRATION=1，且测试后端运行在 7861（MySQL 3307 / Redis 6380 / 独立 Chroma）。
"""
import os
import uuid

import httpx
import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("AGENTCHAT_INTEGRATION") != "1",
    reason="需要 AGENTCHAT_INTEGRATION=1，且测试后端运行在 7861",
)

ES_URL = os.getenv("AGENTCHAT_TEST_ES", "http://127.0.0.1:9200")


def _create_knowledge(client, headers):
    name = "it" + uuid.uuid4().hex[:6]
    response = client.post(
        "/knowledge/create",
        json={"knowledge_name": name, "knowledge_desc": "集成测试用临时知识库，跑完自动删除"},
        headers=headers,
    )
    assert response.json()["status_code"] == 200, response.text
    rows = client.get("/knowledge/select", headers=headers).json()["data"]
    return next(item["id"] for item in rows if item["name"] == name)


def _upload_and_ingest(client, headers, knowledge_id, marker):
    content = f"""# 蓝鲸计划说明（{marker}）

蓝鲸计划是 2026 年启动的内部知识管理项目。

- 项目负责人：李雷
- 项目预算：人民币 380 万元

本文件用于集成测试，检索结果中应包含负责人姓名。
"""
    upload = client.post(
        "/upload",
        files={"file": ("integration.md", content.encode("utf-8"), "text/markdown")},
        headers=headers,
    )
    assert upload.json()["status_code"] == 200, upload.text
    file_url = upload.json()["data"]

    created = client.post(
        "/knowledge_file/create",
        json={"knowledge_id": knowledge_id, "file_url": file_url},
        headers=headers,
    )
    assert created.json()["status_code"] == 200, created.text

    files = client.get(
        "/knowledge_file/select",
        params={"knowledge_id": knowledge_id},
        headers=headers,
    ).json()["data"]
    assert len(files) == 1
    assert files[0]["status"] == "success"


def test_knowledge_flow_and_cleanup(client, auth_headers):
    marker = f"BLUEWHALE-{uuid.uuid4().hex[:8]}"
    knowledge_id = _create_knowledge(client, auth_headers)
    try:
        _upload_and_ingest(client, auth_headers, knowledge_id, marker)

        retrieval = client.post(
            "/knowledge/retrieval",
            json={"query": f"{marker} 的项目负责人是谁？", "knowledge_id": knowledge_id},
        )
        assert retrieval.status_code == 200
        content = retrieval.json()["data"]
        assert isinstance(content, str)
        assert "李雷" in content

        deleted = client.request(
            "DELETE",
            "/knowledge/delete",
            json={"knowledge_id": knowledge_id},
            headers=auth_headers,
        )
        assert deleted.json()["status_code"] == 200, deleted.text

        rows = client.get("/knowledge/select", headers=auth_headers).json()["data"]
        assert all(item["id"] != knowledge_id for item in rows)
        assert httpx.get(f"{ES_URL}/{knowledge_id}", timeout=10).status_code == 404
    finally:
        # 已删除时返回 500 属预期，这里只做兜底清理
        client.request(
            "DELETE",
            "/knowledge/delete",
            json={"knowledge_id": knowledge_id},
            headers=auth_headers,
        )
