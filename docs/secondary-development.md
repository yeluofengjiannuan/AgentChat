# 二次开发说明：RAG 检索优化与 MCP 工具编排

> 基于开源项目 AgentChat 的二次开发说明。本页记录在 RAG 检索链路与 MCP 工具调用上的改动、设计取舍、
> 评测方法与实测结果。

## 背景

原项目的 RAG 链路"能用但不可度量"：检索质量没有评测集、延迟没有拆解、外部依赖（重排/向量化/ES）
没有超时保护，ES 关键词检索实际上恒 0 命中。二次开发围绕三件事展开：

1. 修复检索链路的可用性问题；
2. 为外部依赖补齐超时与熔断，避免整条检索被慢服务拖死；
3. 建立可量化的评测集，逐项记录修改前后对比；同时为 MCP 工具调用增加风险分级与人工确认。

## RAG 检索链路

### 改动清单

| 问题 | 改动 | 配置项 | 代码位置 |
|---|---|---|---|
| ES 关键词检索恒 0 命中 | 查询模板 `operator: and` + `minimum_should_match: 75%` + fuzziness 改为 `or` + 60%、去掉 fuzziness | `rag.enable_ik_analyzer` | `agentchat/config/es_index.py` |
| 重排只能对接 DashScope | 按 base_url 识别 SiliconFlow 的 Cohere 风格请求体 | `multi_models.rerank.*` | `agentchat/services/rag/rerank.py` |
| 重排无超时 | `asyncio.wait_for` 限制总耗时，超时/异常/空结果降级为召回顺序（分数 1.0） | `rag.rerank_timeout`（默认 1.5s） | `rerank.py` |
| embedding 无超时、失败即整条检索失败 | 单次预算 + 连续失败 N 次才熔断；熔断期检索降级为 ES-only | `rag.embedding_timeout`（1.2s）、`embedding_failure_threshold`（3）、`embedding_cooldown`（30s） | `agentchat/services/rag/embedding.py` |
| ES 不可达时每条检索等 ~10s | `client.options(request_timeout=...)` + 连续失败熔断；熔断期跳过 ES、只用向量 | `rag.es_timeout`（1.0s）、`es_failure_threshold`（3）、`es_cooldown`（30s） | `agentchat/services/rag/es_client.py` |
| 查询重写开销大且无开关 | 改为配置开关并校验输出结构（支持 `{variations:[...]}`，坏 JSON 回退原问题） | `rag.enable_query_rewrite`（默认 true，保持原行为） | `agentchat/services/rewrite/query_write.py` |
| 重写多条问法逐条向量化 | 先批量向量化再按问法分发给各知识库；向量化失败整体降级 ES-only | — | `agentchat/services/rag/retrieval.py`、`vector_stores/*` |
| 切块参数不生效 | 从 `rag.split` 读取 chunk_size/overlap_size 构造 parser | `rag.split.chunk_size`（500）、`overlap_size`（100） | `agentchat/services/rag/doc_parser/markdown.py` |
| 启动时 create_all 建表 | 引入 Alembic 基线迁移 | — | `migrations/`、`alembic.ini` |
| 知识库删除残留数据 | 文件记录 → Chroma → ES → 知识库行级联删除 | — | `agentchat/api/services/knowledge.py` |

### 关键设计取舍

- **熔断按"连续失败"计**：最初"单次失败即熔断 30s"会把一次抖动放大成整条检索降级；改为连续 3 次才熔断，
  单次失败只记录。
- **ES 与 embedding 方向相反**：ES 熔断后只用向量检索，embedding 熔断后只用 ES 关键词检索；
  两者互为兜底。
- **批量向量化**：重写把 1 个问题扩成 3 条问法时，embedding 调用从 3 次降为 1 次；向量化失败或返回
  条数不符时整体降级，不再逐条重试。

## MCP 工具调用编排

原项目里 HITL（人工确认）只用于 `register_mcp_server` 一个内置工具；已注册 MCP 工具的实际调用
（`RegisterMcpService.call_tool` → `execute_http_tool`）是直接执行、无重试的。本次新增：

- `agentchat/services/tool_graph/risk.py`：风险分级——工具名含 `send/delete/remove/drop/reset/pay/refund/grant/revoke/cancel`
  或 HTTP 方法为 `DELETE/PUT/PATCH` → high；其余 `POST` → medium；`GET` → low；输出 `{level, reasons}`。
- `agentchat/services/tool_graph/graph.py`：`ToolCallGraph`，LangGraph `StateGraph`：

```text
START → prepare → assess ─(high)→ confirm ─(approve)→ execute ─(失败)→ retry → execute
                          └(low/medium)→ execute           └(reject)→ cancel
    execute ─(成功)→ finalize；重试超限 → degrade
```

  `confirm` 节点用 `interrupt()` 挂起，`InMemorySaver` 保存状态，恢复用 `Command(resume=decision)`；
  执行失败自动重试一次，仍失败降级。执行器与分级器通过构造参数注入，便于单测和替换真实执行器。
- `agentchat/services/tool_graph/guard_service.py`：把图包装成可挂起/可恢复的服务（按 `thread_id` 存待审批实例）。
- `agentchat/api/v1/tool_guard.py`：两段式接口
  - `POST /api/v1/tool_guard/invoke`：`{server_key, tool_name, arguments, method}`；高危返回
    `pending_approval + thread_id + risk`，低风险直接 `completed`；
  - `POST /api/v1/tool_guard/approve`：`{thread_id, decision}`；approve 恢复执行、reject 取消；重复审批 404。

边界：执行层**复用** `RegisterMcpService.call_tool`，不改现有工具调用路径；新接口不被调用即零影响；
待审批状态在内存里，进程重启会丢。

## 评测方法与结果

> 评测时间：2026 年 11 月。以下耗时均为**相对时间口径**：测试在单机 + 虚拟机（MySQL / Redis / ES）
> 混合环境中进行，并调用外部模型服务，存在资源竞争和服务排队，绝对耗时会波动，仅用于同一环境下的
> 前后对比。评测脚本执行与数据整理由 AI 助手协助完成，结论以本地实测结果为准。

- **评测集**：自建小规模企业文档语料（约 30 篇），配 90 条正例 + 30 条负例；另有 15 条不出现原文
  关键词的改写型难例。正例关键词校验过能在原文找到，负例主题词确认不在语料中。
- **指标**：ContextHit@10（检索结果包含期望关键词）、严格命中（包含全部关键词）、负例拒答
  （返回 `No relevant documents found.`）、延迟中位；每个配置跑 3 轮汇总。
- **路径**：检索级为进程内调用 `/knowledge/retrieval` 同路径；答案级为 Agent 端到端。

### 结果

| 项目 | 修改前 | 修改后 |
|---|---|---|
| ES 关键词命中（3 条样本） | 0 / 0 / 0 | 5 / 2 / 1 |
| 仅 ES（embedding 失败）降级召回 | 0/24 | **16/24** |
| ES 不可达（模拟卡 10s） | 10.96s / 10.64s | **1.62 / 1.54 / 1.59s**；连续 3 次失败熔断后 0.59s |
| embedding 卡死（3s） | 10.72s / 11.75s | **5.78s / 1.91s**（熔断生效） |
| 重排卡死（模拟 4s） | 7.50s / 7.26s | **5.00s / 4.41s**（1.5s 截断降级） |
| 重写问法 embedding 调用 | 3 次/条 | **1 次/条** |
| 重写问法 embedding 平均耗时（20 题、重写开） | 867ms | **342ms** |
| ES 正常时检索（一轮验证） | 59/60、20/20、581ms | 59/60、20/20、581ms（无回归） |

**最终配置（重写关闭，3 轮汇总）**：检索命中 **98.9%**（178/180）、负例拒答 **100%**（60/60），
延迟中位 **760ms**；重写开启时命中 98.3%、延迟中位 4019ms。答案级（2 轮汇总，120 正例 / 40 负例）：
答案命中 **99.2%**（119/120）、负例拒答 **100%**（40/40），延迟中位 **2748ms**（旧基线平均 8.4s）。
语料扩展到约 30 篇后，检索命中与负例拒答保持同一水平（98.9%、30/30）。

**难例与模型对比**：15 条改写型难例上当前配置命中 80%（12/15）；换用更大的重排模型可到 15/15，
但负例拒答、延迟与成本变差，答案级反而下降，因此保留当前配置并记录为已知限制。

## 复现

仓库内可复现的是单元测试与集成测试（`src/backend` 下）：

```powershell
# 单元测试（CI 等价：临时 SQLite + 占位模型 Key）
$env:AGENTCHAT_CONFIG="agentchat/config.local.ci.yaml"
.\.venv\Scripts\pytest.exe tests -q

# 集成测试（需独立 MySQL 3307 / Redis 6380 / ES 9200 + 7861 后端）
# 复制 agentchat/config.test.example.yaml 为 agentchat/config.local.test.yaml 并填入 Key
$env:AGENTCHAT_INTEGRATION="1"
$env:AGENTCHAT_TEST_ES="http://127.0.0.1:9200"
.\.venv\Scripts\pytest.exe tests\integration -q
```

## 已知限制与后续方向

1. **重排绝对阈值**：`min_score=0.1` 对描述型问题偏严，改写型难例命中 80%；相对阈值经实测不可行
   （难例分数与负例分数重叠），换更大模型有取舍（见上）。
2. **小语料**：约 30 篇文档的语料规模有限，检索命中接近上限，更多说明"小规模检索可用"；更难的是
   改写型问题。
3. **负例为自建**：30 条均为"主题词不在语料"的负例，未覆盖跨文档拼词型难负例。
4. **工具守护**：待审批状态在内存（`InMemorySaver`），生产需换持久化 checkpointer；目前是独立接口，
   未接入现有 Agent 工具调用路径，也没有前端审批界面。
5. **后续方向**：可引入公开中文检索/问答评测集做交叉验证，补充自建评测集的覆盖范围。

## 相关代码与 PR

- 检索：`services/rag/{retrieval,es_client,embedding,rerank,handler}.py`、`config/es_index.py`、`vector_stores/*`
- 重写：`services/rewrite/query_write.py`、`services/rag/config_flags.py`
- 工具编排：`services/tool_graph/*`、`api/v1/tool_guard.py`
- 测试：`tests/test_{rerank_timeout,es_query_template,embedding_timeout,query_rewrite,es_timeout,batch_embedding,tool_graph,tool_guard_service}.py`
- 相关 PR：#6–#14（RAG 优化与 MCP 工具编排）、#15（测试基建）
