# Plan 018: 为语义地图增加可恢复构建任务与自动失效重建

> **Executor instructions**: 只在 Plan 017 已形成提交级可信基线后执行。复用仓库现有 PostgreSQL lease、`FOR UPDATE SKIP LOCKED`、bounded retry 和 worker session 约定；不要在 FastAPI 请求内创建不可恢复的 `asyncio.create_task()`，也不要让地图构建阻塞 Index Runner 的激活事务。
>
> **Drift check**: 对比 Plan 017 完成提交与当前 `semantic_map_versions`、source-state helper、`ActivationService`、logical delete、`main.py` lifespan、`runner.py` 和现有 job models。若 source generation 尚未落地、Phase 1 仍为脏未提交文件、或构建状态仍与 current pointer 混为一体，则 STOP，先完成/修订 Plan 017。

## Status

- **Priority**: P0
- **Effort**: L
- **Risk**: HIGH
- **Depends on**: 017
- **Category**: jobs / lifecycle / reliability
- **Planned at**: commit `8f3b3fb`, 2026-09-22 research baseline
- **Phase mapping**: Phase 2 infrastructure

## Why this matters

当前地图只能通过 `study-agent-semantic-map --course-id ...` 手工生成，且先在事务外算 UMAP，算完才创建 `building` version。用户看不到真实进度；进程崩溃可能留下永久 building；新 revision 激活或文档删除后只会看到 stale，不会自动得到新地图。Atlas 风格页面必须把“旧地图仍可浏览”和“新地图正在构建”分开，而不是在 rebuild 期间用空白页替换可用版本。

本计划建立一个独立、可恢复、course-scoped 的语义地图 job 生命周期。它仍只读取已有 embeddings，不调用 provider，也不成为 RAG 激活成功的前置条件。

## State model

新增独立 `semantic_map_jobs`（或等价的明确 job table），不要把 `semantic_map_versions.status` 同时当队列状态和发布状态。建议字段：

- `id`, `user_id`, `course_id`
- `requested_source_generation`, `requested_embedding_model_id`（允许为空，见模型选择规则）
- `action`: `rebuild | invalidate_only`
- `status`: `pending | running | retry_wait | succeeded | stale | failed | cancelled`
- `attempt_count`, `available_at`, `lease_owner_id`, `lease_token_hash`, `lease_version`, `lease_expires_at`, `heartbeat_at`
- `map_version_id`（成功/候选时可空外键）
- `failure_code`, `created_at`, `updated_at`, `completed_at`

约束：

- 对同一 `(user_id, course_id, requested_source_generation, requested_embedding_model_id, action)` 的 non-terminal job 保证至多一个；由于 model ID 可为空，必须使用 `coalesce(requested_embedding_model_id, '')` 或按 `action` 拆分 partial unique index，不能让 PostgreSQL NULL 语义绕过 coalescing，也不能让已完成/失败历史阻止用户再次 retry。`invalidate_only` 也必须按 generation coalesce，但不创建/发布 projection version。
- `running` 必须有 owner、token hash、单调递增 lease version 和未过期 lease；非 running 必须清 lease；attempt count 非负。
- 每个 save/heartbeat/finalize/publish 都必须用 `(job_id, owner, lease_version, token)` 条件检查实现 fencing；旧 worker 即使进程未退出也不能写 points 或 current pointer。
- job status 不改变 `semantic_map_current`；只有候选 version 原子 publish 后 current pointer 才更新。

API/read model 同时表达：

- `current_map`: 可用的 published map（可能基于前一个 generation）。
- `freshness`: `fresh | stale | not_ready`。
- `build`: `idle | queued | running | retry_wait | failed`，含安全的 failure code 和 requested generation。
- `invalidate_only`、missing model、missing source-state、no/incomplete embeddings 返回稳定 build reason；不会把它们伪装成 queued rebuild，也不会生成空 ready map。

若 source 已失效，旧点是否能展示仍由 Plan 017 的授权/freshness 规则决定；不能为了“旧地图可见”而展示已删除 source。对于仅新增 revision 的 stale 情况，可保留旧 current metadata 供状态说明，但点暴露规则必须 fail closed。

## Scope

**In scope**:

- Job migration/ORM/repository/runner/CLI。
- source generation 变化后的幂等 enqueue；明确 model selection：优先复用当前 active map/model或当前 dense index 的明确 model identity；不得从只含 lexical metadata 的 manifest 猜 model。若删除/失效后没有可用 model，则创建 `invalidate_only` job，仅推进 freshness/清理状态，不声称可 rebuild；retired/ambiguous model 必须 fail closed并给稳定 reason code。删除操作本身不能依赖一个不存在的 model 参数。
- lease expiry recovery、bounded retry、coalescing、failure/stale 状态。
- 独立的 current-map 与 build-status API/UI 表达。
- 管理/用户可触发的幂等 rebuild endpoint（只 enqueue，不在请求内投影）。

**Out of scope**:

- 搜索/筛选/选择/retrieval overlay（019）。
- 主题聚类（020）。
- distributed queue、Redis/Celery/Kafka、进度百分比估算。
- embedding generation、RAG activation rollback 或让地图失败阻塞文档 ready。

## Implementation steps

### Step 1: Add the durable job schema

从 Plan 017 的 migration head 新建 Alembic revision；不要改写已应用 migration。实现组合 scope foreign keys、claim index 和状态/lease check constraints。`map_version_id` 必须绑定同一 user/course scope。

定义 retention：默认保留最近成功版本和有限数量 job/history；本计划可先提供显式 cleanup repository 方法和测试，不要在没有运营要求时自动删除当前/审计所需记录。

**Verify**:

- upgrade/downgrade 在 disposable DB 通过。
- migration head tests 更新且单一 head。
- cross-course map-version attachment 被数据库拒绝。
- duplicate generation enqueue 被唯一约束/coalescing 阻止。

### Step 2: Enqueue in the same transaction as source generation changes

扩展 Plan 017 的 source-state helper，使“递增 generation + enqueue newest requested generation”在同一 transaction 完成：

- successful active revision switch/rollback。
- logical document deletion that removes an active source。
- 将来任何 corpus-role/review-status active-source mutation。

规则：

- 只 enqueue；绝不在 activation/delete transaction 中读取所有 vectors 或运行 UMAP。
- 多个快速变更 coalesce：较老 pending/retry job 可标 stale/cancelled；running job可完成计算，但 publish generation gate 会拒绝旧结果。
- 若没有完整 active embeddings，job 可等待/失败为稳定 reason code；不要调用 provider 补齐。
- job enqueue 失败必须让同一事务回滚或由数据库约束保证不会出现“generation 已变但永远无 job”的半状态。

为现存课程提供一次显式 backfill/enqueue 命令，只读取 source-state 和现有 embedding completeness，不自动启动 Index Runner。

**Tests**:

- activation transaction 成功 → generation+1 且一个 job。
- transaction rollback → 两者都不发生。
- logical delete → 立即 enqueue，不等 physical cleanup。
- burst of N mutations → 最终只需构建最新 generation；旧 job 不可 publish。

### Step 3: Implement claim, lease, heartbeat, and bounded retry

参考 `PostgresIndexRepository.claim()` 和现有 learning/note runner，但建立 semantic-map 专用 runner：

- `pending/retry_wait available_at <= now` 或 lease-expired `running` 可被 `FOR UPDATE SKIP LOCKED` claim。
- claim 递增 attempt/lease version，生成一次性 token hash，设置 owner/expiry，返回包含 fencing token 的小型 work descriptor。
- 在读取完整 source snapshot 前再次确认 job generation/model 仍是目标；落后则 `stale`，不算失败。
- UMAP 是 CPU-bound；从 async event loop 移到 bounded worker thread/process，单机默认 semantic-map concurrency = 1，防止阻塞 API。
- 运行时间可能超过 lease 时定时 heartbeat；每个写路径都调用现有 jobs 风格的 active-lease assertion（owner、token、lease version、attempt、expiry和 source/deletion epoch）；lost lease 的 worker 不得 save/publish。
- retry 只覆盖可分类的暂时性数据库/资源错误；source changed → stale，missing embeddings → stable failed/waiting code，不做无限 retry。
- 达到 max attempts 后 `failed`，保留 current pointer。

把 CLI 改为：enqueue 指定 course/generation；可选 `--run-once`/独立 runner process 处理一个 job。不要保留绕过 job table 的第二套发布路径。明确生产落点：新增 settings（enabled/poll interval/lease/max attempts）、API lifespan 中的 startup recovery/shutdown，或独立受 supervisor 管理的 `study-agent-semantic-map-runner` 进程；`--run-once` 只用于运维/测试，不能作为自动失效机制。health/status 必须能报告 queued/running/failed，但不能泄露路径或正文。

**Verify**:

- 两个 runner 并发 claim 不会拿到同一 job。
- lease expiry 后第二 runner 可恢复；第一 runner 后续 save/heartbeat/publish 均被 owner+token+lease-version fencing check 拒绝。
- runner crash simulation 后 job 可恢复，不留下永久 building。
- UMAP 执行期间 event loop health probe 仍响应。
- failure/stale 不替换 current pointer。

### Step 4: Create the visible version before expensive computation

claim 后不要再依赖现有 `current_with_points()` 对“无 current 时最新 building version”的 fallback；应先迁移/标记历史 orphan `building` rows，并删除该 fallback，让 job 成为唯一 build-status 来源。

推荐：job 是可见 building 资源，version 仍保持“有完整 projection metadata 才创建”的不可变语义。先在 job 中记录 target generation/model/parameters，投影成功后一次性创建 immutable version + points；这样避免把半成品 version schema 放宽。若实现选择 candidate version，必须显式 job FK、lease fence、完整字段生命周期和 orphan recovery，不得保留两套状态语义。API build status 来自 job，不再从“找最新 building version”推断。

构建步骤：

1. claim/fence。
2. load high-dimensional snapshot and verify completeness。
3. project off event loop。
4. transactionally create immutable version + bulk insert points。
5. lock/fence job + source generation + course，完整 fingerprint recheck。
6. publish version/current pointer，job succeeded。

如果 Step 4 前 source 变化，job stale 且不写 points；如果 points 写入后 publish fail，candidate version stale/failed 可由 retention cleanup 删除。

### Step 5: Expose build state and an idempotent rebuild command

扩展 API（具体路径可按现有 router 习惯，但 contract 要清晰）：

- `GET /courses/{course_id}/semantic-map`：返回 current map metadata/points、freshness 和 latest build summary。
- `POST /courses/{course_id}/semantic-map/rebuild`：Principal 授权后为 current generation 幂等 enqueue，返回 `202` job summary；不能接受 arbitrary user/model/course scope。

前端：

- queued/running 时显示“正在更新”，并轮询 bounded status；若 current map仍 fresh，继续可交互。
- stale 且点不可展示时显示 rebuild 状态和安全的 retry action。
- failed 显示 retry button 和 stable user-facing message，不显示 exception/路径/SQL。
- 组件 unmount 后停止轮询；成功后 invalidate map query。

不要实现伪进度百分比；可以显示状态和开始时间。

### Step 6: Operational and real-data acceptance

在 disposable DB 执行 crash/concurrency/retry integration matrix。在 `study_agent_eval`：

- enqueue current 945-point generation。
- 验证一次自动/runner build 成功且 map result与 Plan 017 deterministic contract一致。
- rebuild 期间旧 current pointer不消失，但 source generation 已变化时旧点仍按 Plan 017 fail closed；保留指针不等于继续展示 stale/deleted points。
- 触发合成/可回滚 source-generation test 只能在专用测试课程/数据库；不能删除或修改真实课程文档来验收。
- 记录 queue wait、snapshot load、projection、write、publish 总耗时和 peak RSS；不记录文本/向量。

## Verification gates

```text
migration upgrade/downgrade + single-head tests
historical `building` row migration/orphan recovery tests
semantic job repository/runner unit tests
PostgreSQL concurrency, lease-expiry, coalescing integration tests
focused semantic API/frontend tests
make generate
make lint
make typecheck
make build
fresh-server semantic E2E
make test (classify unrelated known failures)
git diff --check
```

## Done criteria

- 每次 active semantic source generation 变化都能事务性 coalesce/enqueue rebuild。
- 一个可恢复 runner 在 lease/fencing 下构建，崩溃不会永久卡住。
- 地图任务失败或 stale 不影响文档 activation、RAG 或旧 current pointer。
- API/UI 分别表达 current map freshness 和 latest build status。
- 手工 CLI 与自动路径使用同一 job/publish contract。
- 真实 945 点构建有 aggregate timing/RSS evidence，且无 embedding provider 调用。

## STOP conditions

- Plan 017 generation/fingerprint/read-path 还未稳定。
- 方案需要在 ingestion transaction 内运行 UMAP或等待 semantic runner。
- background task 不可持久化/恢复，或缺少 lease fencing。
- 删除/换 revision 后仍可通过“旧地图可见”路径暴露旧 points。
- 自动恢复需要重新 embedding、访问外部 Atlas/LLM，或改变 RAG active pointer。

## Maintenance notes

地图是派生资源，source truth 仍是 active Document/Revision/Chunk/Embedding。未来 Plan 020 的 topic build 可以共享 job orchestration模式，但应有独立 algorithm/version/output status，不能把 clustering 成功变成 2D map 发布的必要条件。
