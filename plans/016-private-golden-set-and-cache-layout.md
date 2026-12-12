# 016 · 私有金标集与缓存布局改造计划

## 背景与目标

RAG 管线（Dense + BM25S + RRF + Rerank）已可用，但缺少三样东西：

1. **可测量的评测**：现有 `evals/rag` 只有 6 行公开 seed（协议测试用），没有基于真实课程资料的规模化金标集，也没有 faithfulness 指标。任何检索改动都无法用数字判断收益。
2. **缓存友好的 prompt 布局**：`deepseek.py _request_payload` 把 query 放在 payload 最前，易变字段打头导致 DeepSeek context caching 命中率恒为 0；`cache_hit_tokens/cache_miss_tokens` 已在 `_normalize_usage`（deepseek.py:91-92）映射但从未被利用。
3. **分块质量升级**：chunker v1 按字符贪心聚合（1200 字符、无重叠），表格/公式与正文混切，且 embedding 无内容级缓存（换 revision 全量重嵌）。

目标：先能测量 → 零风险缓存 → 分块升级 → 父子块检索。每阶段独立交付，用阶段 1 金标集做 before/after 回归。

## 范围（已确认）

四阶段推荐范围。**不做**：contextual retrieval（索引期 LLM 前缀）、HyDE/step-back 查询改写、答案缓存、语义缓存——待阶段 1 数字出来再评估。

金标集数据源：用户本地真实课程资料（`~/Desktop/学校/`），走「工作区外私有 manifest」协议，原文件与金标集不进仓库。第一批为**操作系统**课程（资料最全），计网/计组/算法后续复制模式。

## 阶段 1 · OS 私有金标集 + 三指标

### 1a 语料入库（隔离评测环境）

- 隔离数据库 `study_agent_eval`（不碰开发库），API 实例 `127.0.0.1:8001`
- 语料（corpus_role）：9 份课件 PDF（LibreOffice 转换，第 3/6 章用原版）+ 综合习题集**不**入库（详解版带答案会泄题）+ 7 份课后作业题目 PDF + 4 份参考答案 PDF（`gold_answers`）
- 出题源（不入库）：`2023-2024B试题整理与详解.md`、`2023操作系统试卷A+B整理与详解.md`、综合习题集详解 md
- 管理员账号负责审批文档，独立的语料账号走用户路由

### 1b 金标集构建

- 新建 `evals/rag/build_private_golden.py`：解析出题源（workbook/paper 两种格式）→ 84 题候选 → 关键词重合度推荐 top-8 chunk（jieba 分词，复用 `ChineseTokenizer`）→ 人工确认相关 chunk（1~3 个/题）→ 追加写 JSONL（支持中断续标）
- 兼容激活前标注：读 `preview_revision_id` 的 chunk（chunk id 为内容哈希，激活后不变）
- 产物：`~/Desktop/学校/操作系统/考试/golden/rag-golden-os-v1.review.jsonl`（工作区外）
- 目标规模：60~80 answerable + 8~10 expect_abstain（跨课程/超纲题）

### 1c 指标扩展

- `evals/rag/report.py`：`RagMetrics` 增加 `recall_at_5`/`recall_at_10`/`faithfulness_mean`；`RagCaseObservation`/`RagCaseResult` 增加可选 `FaithfulnessObservation`（聚合分 + supported/total claims + judge model，**不携带原文**，`contains_raw_text=False` 协议不破）；校验：faithfulness 仅限 live-provider 且已回答的 case
- 新建 `scripts/run_private_eval.py`：HTTP 驱动真实问答链路（建会话→提问→轮询快照）→ 从 `RetrievalTraceModel`（`retrieval_trace_id`）重建完整排名（rerank 优先、否则 fused）→ LLM-as-judge 判 faithfulness（`JsonCompletionProvider.complete_json`，claims 对照引用 quote + 参考答案要点）→ `build_rag_report(limit=10)` 写入 `.local/`（0600）
- 凭据纪律：`--attest-credentials-rotated` 显式旗标，证明 live 凭据仅运行时注入

**验收**：私有集出完整报告；`pytest tests/evals` 全绿；公开 seed 路径行为不变。

## 阶段 2 · 缓存友好布局 + 命中记账

- `_request_payload` 字段重排：`response_schema_version → conversation_context(只增) → learner_memories(hash 排序) → passages → conversation_summary → standalone_question → query`（现状 query 打头是命中率恒 0 的根因）；`complete_json` 同步处理
- memories 排序稳定化；summary 保持在易变尾部
- 记账：验证 cache_hit/miss tokens 随 usage 落库（`_add_usage` 自动合并），query 事件流增加命中率事件
- 测试：同会话相邻两轮「稳定前缀逐字节一致」单测；mock 断言补字段顺序

## 阶段 3 · Embedding 缓存 + chunker v2

- Alembic 迁移：`embedding_cache(embedding_model_id, content_sha256) → vector`；`replace_embeddings` 先查缓存、只嵌缺失 chunk
- chunker v2（`section-page-v2`）：表格/公式块不与正文混切、超长按句切、~100 字符受控重叠；修 `test_chunker.py` 三条断言
- 金标集回归：v1 vs v2 对比（recall@8 不降、目标升）；重复索引 embedding 调用数显著下降

## 阶段 4 · 父子块检索（零迁移）

- 新 DAO：chunk → `source_block_ids` → blocks 祖先链 → 同祖先 blocks 聚合 `parent_text`（revision_id + principal scope 过滤）
- `Evidence` 加 `parent_text`；passages 用 parent_text，chunk_id/bbox/content_sha256 语义不变；不碰激活完整性等式
- 金标集回归：recall 不降、faithfulness 上升

## 当前状态（2026-09-13 更新）

### 阶段 1 ✅ 完成

- **金标集定稿**：`~/Desktop/学校/操作系统/考试/golden/rag-golden-os-v1.jsonl`，**90 题 = 68 可答 + 22 弃答**（12 道数值计算题经补偿扫描确认语料无对应算例，转 `expect_abstain`；10 道跨课程弃答题为人工构造）。可答题平均 4.0 个相关 chunk，seed 校验通过。
- **标注方式**：`evals/rag/auto_label_golden.py` 自动标注（存储向量语义召回 + 关键词召回 → judge 逐 chunk 判相关性 + 理由审计日志），用户抽查 10 题（`audit-sample.md`，含 chunk 正文），无异议。
- **语料修正**：4 份课后参考答案 PDF 由 `gold_answers` 转为 `corpus` 角色并完成索引（计算题答案可被检索）。
- **基线报告**（`.local/evals/rag/private-os-baseline/report.json`，deepseek-flash @ TokenRhythm）：
  - recall@5 = 0.649，recall@8/10 = 0.775，MRR = 0.827，RELEVANT_EVIDENCE_MISSED 仅 2 题——**检索是强项**
  - citation_coverage = 0.21——**最大短板**：大量可答题被模型弃答转通识兜底（CITATION_MISSING 49）
  - faithfulness = 0.686，abstention_accuracy = 0.822，延迟 p50 14.5s / p95 29s
  - 已知问题：TokenRhythm 间歇性 PROVIDER_BAD_RESPONSE（约 1/6~1/3，重试后仍失败的查询记 failed）

### 阶段 2 ✅ 代码完成

- `_request_payload`（deepseek.py）字段重排为缓存契约顺序：`response_schema_version → conversation_context(只增) → learner_memories(content-hash 排序) → passages → conversation_summary → standalone_question → query`；GeneralKnowledge 兜底 payload（service.py）同步调整；planner payload 原本已合规。
- 命中记账：`query.completed` 事件带 `cache_hit_tokens`/`cache_miss_tokens`（`_cache_usage_fields`）；`_add_usage` 自动并入 `query.usage`。
- 新增 `tests/unit/test_deepseek_cache_layout.py`：字段顺序契约、记忆排序确定性、**多轮对话共享历史字节前缀**三条断言（539 全绿）。
- **测量限制（如实）**：TokenRhythm 将 usage 归一化为 `input_tokens/total_tokens/output_tokens`，不透出缓存命中字段——命中率直接测量需官方 api.deepseek.com 凭据；缓存收益在计费与首 token 延迟上体现，总延迟由生成时长主导。
- 聚合查询：`SELECT SUM((usage->>'cache_hit_tokens')::int), SUM((usage->>'cache_miss_tokens')::int) FROM query_events WHERE event_type='query.completed' AND payload ? 'cache_hit_tokens';`

### 阶段 3 ✅ 代码完成（2026-09-13）

- **embedding_cache**：迁移 `20260913_0023`（全局内容寻址缓存，键 = (模型, content_sha256)，跨用户跨 revision 复用）；仓库新增 `cached_vectors`/`save_embedding_cache`；runner 嵌入循环改为「缓存命中 → 只嵌缺失 → 回填缓存」，日志输出 `chunks/embedded/cache_hits`。迁移头测试常量同步更新。
- **真机验证**：同内容课件重传第一遍 `embedded=21 cache_hits=0`（v2 分块文本变化，符合预期）并将 21 向量写入缓存；第二遍重传 `succeeded` 且缓存表无新增——**21/21 全部命中缓存，embedding API 调用为 0**。
- **chunker v2（section-page-v2）**：表格/公式/代码块原子化（不与正文混切）；超长块按句切分且相邻片段携带受控重叠（`overlap = min(overlap_chars, fragment_limit//4)`，重叠从 fragment 预算内出，不超 max_chars）；现有三条 chunker 契约断言在 v2 下原样通过，新增原子块隔离与重叠两条测试。

### 阶段 4 ✅ 完成并通过金标集回归（2026-09-13）

- **实现**：零迁移父子块检索——`_authorize` 页级拉取 revision_blocks，按 source blocks 的根祖先聚合同节内容，作为 `parent_text` 挂在 `AuthorizedEvidence`；passages 用 `parent_text`（chunk id/locator/bbox 仍为 chunk 级）；引用验证器接受来自 parent 上下文的引文。
- **金标集回归**（同一 90 题，parent_text vs 基线）：

| 指标 | 基线 | parent | 变化 |
|---|---|---|---|
| recall@5 / @8 / MRR | 0.649 / 0.775 / 0.827 | 0.649 / 0.778 / 0.827 | 对照组不变 ✓ |
| **faithfulness** | 0.686 | **0.783** | **+0.097** |
| **citation_coverage** | 0.21 | **0.30** | **+0.09** |
| abstention_accuracy | 0.822 | 0.844 | +0.022 |
| CITATION_MISSING | 49 | 42 | -7 |

- 结论：更完整的 grounding 让 7 道原本转通识兜底的题变成了带引用的课程回答，忠实度与覆盖率同步上升；检索对照组不动，证明改动未破坏检索链路。延迟 p50 14.6s→17.8s（prompt 变大的代价），p95 29.1s→26.3s。

### 引用覆盖率攻坚 ✅（2026-09-13，官方端点）

- **诊断修正**：此前的 0.21/0.30 覆盖率被 failed 查询污染（评测脚本把 failed 错算为「有回答无引用」）。真实情况：基线 39 个成功回答中 ~18 个带引用（46%），parent 轮 48 个中 ~27 个（56%）。另外「空引用漏洞」并不存在——`StructuredAnswer` 契约层早已强制课程答案必须带 claims+citations。
- **真正机制**：引用强化 prompt 后 `INVALID_CITATION` 大量出现（两端点均然）——验证器要求模型**逐字回显** bounding_boxes 等长元数据，模型抄写失败 → 修复轮 → 转兜底。
- **修复**：服务端引用组装（`_assemble_citation_metadata`）——模型只负责 citation id + quote（grounding 校验保留），元数据由服务端从授权证据填充；安全测试改写为「伪造元数据被修复 + 未知引用 ID 仍耗尽拒答」两个方向。
- **官方端点结果**（90 题，deepseek-chat）：

| 指标 | TokenRhythm 基线 | 官方端点 + 组装 |
|---|---|---|
| 查询失败 | 49 | **1** |
| 成功回答 | 39 | **83** |
| 可答题正确回答（带引用） | ~18 | **53** |
| faithfulness | 0.686 | 0.722（覆盖扩张下的稀释值） |
| **p50 / p95 延迟** | 14.6s / 29.1s | **6.7s / 12.9s** |
| 弃答准确率 | 0.822 | 0.80（弃答题 19/22 正确拒答） |

- **缓存命中率实测**（官方端点，阶段 2 布局）：
  - **相同 payload 重放：97.4% 命中**（7168/7358 tokens）——期末周高频题被重复提问时成本降 ~10 倍
  - 多轮对话：11.4%——passages 占每轮 token 大头且天然逐题不同，历史前缀共享的理论上限本就有限；另受 provider 写缓存时滞影响
  - TokenRhythm 不透出缓存字段，命中率直测必须官方端点

### 阶段 5 · 计算题代码工具化 ✅（2026-09-13）

- **协议**：证据回答协议新增第三个模型可选形态 `{"kind": "needs_computation", "reason", "code"}`——仅当题目需要多步数值计算且 passages 只含题目参数不含算得的结果时使用。不新增 AnswerStatus（契约 extra=forbid + DB 终态枚举不可撞），service 层在 StructuredAnswer 验证前嗅探 `kind` 分流。
- **沙箱**：`modules/answering/computation.py` 复用 `study_worker.sandbox.RestrictedProcessRunner`（共享内核决策：同一 uv workspace 的独立工具模块）——代码写一次性 0700 目录，`python -I` 隔离模式执行，CPU rlimit 20s + 墙钟超时 30s + 输出 64KB 上限 + 环境白名单。五态归一化：正常/语法错误/挂起超时/CPU 击杀/输出超限。
- **循环**：`TrustedAnswerService.answer` 的 prompt 构建挪入循环；`needs_computation` 轮独立预算（默认 2，无沙箱时自动为 0——预算不空转），结果以 `computation_results` 注入下轮 prompt 易变尾部；计算不是证据，最终回答仍必须引用含题目参数的 passage。
- **测试**：沙箱五态单测 + 队列式 fake provider 的四条多轮服务测试（结果回填断言、预算耗尽收敛、沙箱报错反馈、无沙箱即时收敛）；过程中抓到并修复「计算轮计数从未自增导致预算永不耗尽」的真 bug。
- **验收**：90 题回归（结果见最终报告）。

### 阶段 5 · 计算题代码工具化 ✅ 回归验收（2026-09-13）

- **金标集回归**（90 题，v2 语料 + 官方端点，vs 阶段 3d）：
  - **拒答→回答翻转 9 道**：磁盘调度寻道计算 ×2、页面地址转换、信号量算法（D/E 资源同步、读者写者）、DMA 工作原理、双缓冲打印、文件共享——其中 3 道为典型数值计算题，模型生成 Python 精确计算后给出带步骤引用回答
  - 反转 2 道（另两道计算题转为拒答）
  - **净效果：可答误拒 22 → 15（-32%），abstention_accuracy 0.744 → 0.811**
  - recall 对照组完全不变（0.634/0.757/0.812）✓；faithfulness 0.736 → 0.713（轻微稀释）；p50 6.2s → 6.8s（计算轮代价）
  - 查询失败 5 → 8：全部为官方端点残余的 `PROVIDER_BAD_RESPONSE`（约 9% 流式间歇失败，上游问题，与改动无关）
- **修复**：计算轮计数未自增导致预算永不耗尽的真 bug（单测暴露）

### 阶段 3d（金标集回归）——先决条件与注意

直接重传语料会使金标标签失效：chunk id 由 revision_id + 内容哈希派生，v2 分块后全部改变。回归流程必须包含**标签重映射**：对每个 v1 已标 chunk，按文本包含/重叠关系映射到 v2 chunk（一个 v1 chunk 可能对应多个 v2 片段），再重跑 `run_private_eval.py` 对比基线（recall@5 0.649 / @8 0.775 / MRR 0.827 / faithfulness 0.686 / citation_coverage 0.21）。

## 原始计划背景（2026-09-12）

## 风险

1. PPTX→PDF 转换质量（公式页需抽查）
2. 作业 PDF 为扫描件时走 OCR 管线（解析已验证通过）
3. 详解 md 的答案为个人整理，judge 判分以语料证据为准，参考要点仅作辅助
4. chunker v2 内容哈希变化 → 旧文档不重刷，新上传自动用 v2
