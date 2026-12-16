# 后端测试

在 `src/backend` 目录运行自动化测试：

```powershell
uv sync --locked --group dev
uv run --locked pytest tests -q
```

GitHub Actions 的 `CI` 工作流会在推送 `main`、提交 PR 或手动触发时运行后端测试和前端类型检查、构建。后端使用临时 SQLite、占位模型 Key 与本地存储，无需配置 Secrets；同时安装前端依赖，执行 Python 与前端之间的协议测试。

根目录保存可自动收集的回归测试。原 `agentchat/test` 中的 Parallel MCP、Lark 参数测试已移至这里，并更新配置和模块路径。

Lark 参数测试依赖飞书 MCP 的独立依赖 `lark_oapi`，未安装时跳过。

## 集成测试（需要独立测试环境）

`tests/integration/` 下的用例依赖真实中间件（独立 MySQL 3307、Redis 6380、后端 7861），
默认跳过，避免影响 CI。本地运行步骤：

```powershell
# 1. 准备测试中间件（MySQL 3307 / Redis 6380 / ES 9200）
# 2. 使用测试配置启动后端（端口 7861）
cd src\backend
$env:AGENTCHAT_CONFIG="agentchat/config.local.test.yaml"
.\.venv\Scripts\python.exe -m uvicorn agentchat.main:app --host 127.0.0.1 --port 7861

# 3. 另一个终端运行集成测试
$env:AGENTCHAT_INTEGRATION="1"
.\.venv\Scripts\pytest.exe tests\integration -q
```

可选环境变量：`AGENTCHAT_TEST_BASE_URL`（默认 `http://127.0.0.1:7861/api/v1`）、
`AGENTCHAT_TEST_ES`（默认 `http://127.0.0.1:9200`）、
`AGENTCHAT_TEST_USER` / `AGENTCHAT_TEST_PASSWORD`（默认自动注册 `it-user`）。

测试配置示例见 `agentchat/config.test.example.yaml`：复制为 `config.local.test.yaml`（已 gitignore）后填入自己的数据库/Redis/模型 Key。

## 运行环境说明

- `pytest tests -q`（默认）只跑单元/回归测试，使用临时 SQLite、占位模型 Key 和本地存储；
- 本地复刻 CI 的环境变量方式：`AGENTCHAT_CONFIG=agentchat/config.local.ci.yaml`（该文件 gitignored）；
- 需要写文件时（SQLite、日志、上传目录）在沙箱/受限环境下可能因权限失败，正常的本地开发环境不受影响。


`manual/` 保存原目录中的调试脚本、MCP 辅助模块和 A2A 示例。它们可能需要外部服务、额外依赖、凭据或本地文件，部分脚本导入即执行，因此默认 pytest 不收集该目录。运行前检查脚本配置，例如：

```powershell
.venv\Scripts\python.exe -m tests.manual.test_a2a.main
```

本次仅整理目录和更新相关路径，未逐一修复历史调试脚本的旧接口或依赖。
