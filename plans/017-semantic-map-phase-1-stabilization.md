# Plan 017: 固化语义地图 Phase 1，并建立可信性能基线

> **Executor instructions**: 当前 Phase 1 主要存在于未提交工作树中，而不是 `8f3b3fb`。先逐文件审阅并保护用户现有主题切换/CSS 改动，再修正语义地图；禁止用 `reset`、`checkout`、覆盖式格式化或批量还原来“清理”工作树。根目录现有 JPG 不删除、不移动、不登记为语义地图资产。
>
> **Drift check**: 以 `8f3b3fb` 为研究基线，执行 `git status --short`、`git diff --check`，并分别审阅 `services/api/**/semantic_map*`、`apps/web/src/features/semantic-map/**`、migration/OpenAPI/generated contract、`tests/e2e/semantic-map.spec.ts` 及与主题工作重叠的 `WorkspaceShell.tsx`、共享 CSS。若这些文件已经提交、迁移编号已占用，或实际语义地图契约不再与本计划“当前状态”一致，先更新本计划和基线，不要机械套用补丁。

## Status

- **Priority**: P0
- **Effort**: L
- **Risk**: HIGH
- **Depends on**: none；但必须保留现有 Plan 016 RAG 工作及未提交主题工作
- **Category**: correctness / performance / test foundation
- **Planned at**: commit `8f3b3fb`, 2026-09-22
- **Phase mapping**: Phase 2 的前置加固，不新增 Atlas 风格产品能力

## Why this matters

现有 Phase 1 已能在真实课程上显示 945 个 chunk 点，但还不是后续功能可以安全依赖的基线：source fingerprint 包含重建后会变化的 embedding row ID；每次 ready GET 都重新读取 1024 维向量并计算完整 fingerprint；迁移、实现和测试仍混在脏工作树中；Playwright 默认复用旧 Vite server，曾产生与当前代码不一致的失败证据。若先堆搜索、聚类和 retrieval overlay，错误的 stale 判定、昂贵读取和测试漂移会被放大。

本计划只把 Phase 1 变成正确、可重复、可测量的发布基线。它不改变 Dense/BM25/RRF/rerank/EvidenceGate/citation，也不自动调用 embedding provider。

## Research baseline

在只读真实数据审计中确认：

- `study_agent_eval` 中有 1 门活动课程、17 份 approved/ready corpus 文档、945 个 active chunks、945 条 1024 维 embedding。
- 当前活动地图版本为 `semantic-map-projection-v2`，945 个有限坐标，范围约为 `x=-488.89..488.89`、`y=-500..500`；相同输入重复构建可复现。
- 当前 GET 路径在返回点前调用 `load_source()`，因此复杂度约为 `O(points × embedding_dimensions)`，而不仅是读取二维点。
- `source_fingerprint()` 把 `embedding_row_id` 纳入摘要；等价向量删除后重插会造成假 stale。
- `SemanticMapPage.test.tsx` 和部分 E2E mock 仍写 `semantic-map-projection-v1`，与后端 v2 漂移。
- `study_agent_test`、`study_agent_eval` 已在 migration `20260922_0024`；默认 `study_agent` 仍在 `20260913_0023`。集成 fixture 会执行全表 `TRUNCATE ... CASCADE`，绝不能指向业务库或 eval 库。
- 当前完整 Python 回归有 2 个已确认与语义地图无关的 learning fixture 失败；格式门禁有 17 个前置文件问题；security gate 会报告现有未跟踪 JPG。执行者必须如实区分前置失败，不能篡改这些文件来换取绿灯。

### Phase 1 落地状态（实现存在，但未提交）

语义地图 Phase 1 不是“待写代码”，而是“功能可用但未进入版本历史”：

- 后端实现：`services/api/src/study_agent/modules/semantic_map/{fingerprint,projection,repository,service}.py`、`api/routers/semantic_map.py`、`api/schemas/semantic_map.py`、`infrastructure/db/models/semantic_map.py`、`semantic_map_cli.py`、`alembic/versions/20260922_0024_semantic_map.py`——全部未跟踪。
- 前端实现：`apps/web/src/features/semantic-map/**`（未跟踪）以及 `api/client.ts`、`api/types.ts`、`WorkspaceShell.tsx` 路由、`LibraryPage.tsx` 入口（已修改未提交）。
- 测试：`services/api/tests/{unit/semantic_map,integration/test_semantic_map*.py}`、`apps/web/src/features/semantic-map/*.test.*`、`tests/e2e/semantic-map.spec.ts`——未跟踪；`tests/e2e/mockApi.ts`、`tests/e2e/library.spec.ts` 已修改未提交。
- 生成契约：`packages/contracts/openapi/openapi.json`、`apps/web/src/api/generated/schema.ts` 已修改未提交。
- 这些文件与用户现有主题切换/CSS 改动混在同一工作树；`8f3b3fb` 及更早提交都不含 Phase 1 代码。
- 因此“实现完成度”与“是否已落地”是两个独立判断：本计划的验收标准是让该切片正确、可复现、可独立提交，而不是重新实现它。

## Non-negotiable invariants

1. 语义地图只读取已经落库的 embedding；不重跑 Index Runner，不补生成向量，不向 Atlas 或新的外部 embedding/LLM 服务发送课程数据。
2. source freshness 必须 fail closed：被删除、换 revision 或失去授权的点不能因历史 map version 再次暴露。
3. 快速 GET freshness 不得靠读取高维向量；完整 vector digest 只在构建/发布边界计算。
4. fingerprint 表达稳定的语义输入身份，而不是数据库行的物理身份。
5. 所有数据库访问保持 Principal 或 worker scope；跨用户/课程组合外键和现有 source preview 授权保持不变。
6. generated OpenAPI/TypeScript 只能由 `make generate` 产生，不能手改。

## Scope

**In scope**:

- 审阅、修正并形成可提交的当前 Phase 1 migration、ORM、service/repository、API、React/deck.gl 页面和测试切片。
- 修复 fingerprint 的稳定身份。
- 引入只服务于语义地图的 source generation/freshness 契约，使 ready GET 不读取向量。
- 使用服务器已存 bounds 驱动前端初始视图，移除前端为 fit 额外构造完整 `xs`/`ys` 数组。
- 清理 v1/v2 fixture 漂移；建立 fresh-server、多浏览器和真实 945 点性能基线。

**Out of scope**:

- 自动 rebuild queue、lease/recovery、构建按钮（Plan 018）。
- 搜索、筛选、套索、retrieval overlay 和 QA deep-link（Plan 019）。
- 主题聚类与标签（Plan 020）。
- block/image embedding、Arrow、tile、Deepscatter（Plan 021）。
- 任何 RAG 排序、候选、证据或引用契约变化。

## Implementation steps

### Step 0: Reconcile the live Phase 1 slice before editing

建立一份精确 scope manifest，至少包含：

- `services/api/alembic/versions/20260922_0024_semantic_map.py`
- `services/api/src/study_agent/{semantic_map_cli.py,modules/semantic_map/**,api/routers/semantic_map.py,api/schemas/semantic_map.py,infrastructure/db/models/semantic_map.py}`
- 现有模型导出、router 注册、依赖锁文件和 generated contracts
- `apps/web/src/features/semantic-map/**`、API client/types、route、Library 入口
- semantic-map unit/integration/frontend/E2E tests

确认 `0024` 已应用于哪些本地库。既然它已应用于 `study_agent_test` 和 `study_agent_eval`，除非先在可丢弃数据库证明 downgrade/upgrade 且确认没有共享使用者，否则不要悄悄改写已应用 revision 的结构；需要的新 schema 使用下一条 migration。默认业务库的升级单独记录，不能通过测试 fixture 完成。

**Verify**:

- scope manifest 区分“语义地图改动”“主题改动”“现有 JPG”。
- `git diff --check` 无 whitespace 错误。
- migration history 只有一个 head；若下一 revision 编号已被占用则 STOP 并重编号。

### Step 1: Characterize current behavior before changing freshness

先补/固定 characterization tests：

- 相同逻辑 embedding 仅更换 row ID 时，现状会改变 fingerprint（测试先红，作为待修复证据）。
- vector、model identity、active revision、deletion epoch、chunk content hash 改变时 fingerprint 必须改变。
- ready GET 当前会走 source/vector load；用 repository fake 或 SQL statement instrumentation 捕获，而不是靠耗时猜测。
- stale 响应没有 points；跨 Principal 仍返回现有 404/authorization 语义。
- 投影 fixture 全部使用 `semantic-map-projection-v2`。
- 空的 active corpus、active chunks 但 embedding 缺失、embedding 维度错误或含 non-finite 值都不能成为 `ready` 的零点地图；必须产生 `not_ready` 或稳定的 fail-closed build failure code。API reason code至少区分 `SOURCE_STATE_INITIALIZATION_REQUIRED`、`NO_ACTIVE_EMBEDDINGS`、`INCOMPLETE_EMBEDDINGS`、`MALFORMED_EMBEDDING`；坏向量不能通过 `continue` 静默丢弃后发布部分地图。

不要用真实课程正文或向量作为 fixture。使用小型合成向量和现有 disposable PostgreSQL fixture。

**Verify**: 新 characterization tests 能区分 row identity bug、真实 source 变化和 GET-time vector access，并明确 empty/incomplete/malformed source 的状态契约。

### Step 2: Replace physical embedding identity with stable input identity

修改 `modules/semantic_map/fingerprint.py`：

- 将 `SOURCE_FINGERPRINT_VERSION` 提升到新版本。
- 从摘要记录中移除 `embedding_row_id`。字段可以暂留在 snapshot 用于内部诊断，但不能参与 source identity。
- 保留并明确以下稳定字段：user/course scope、document/revision/deletion epoch、chunk ID/ordinal/content SHA-256、embedding model ID/provider/model/dimensions/distance/contract、canonical vector digest。
- 保持排序和 canonical JSON；拒绝 non-finite 或维度不匹配输入应发生在 snapshot 构造边界。

如果实现需要追踪 fingerprint contract，给 map version 增加明确的 `source_fingerprint_version`；不要把版本号埋在无法查询的自由 JSON 中。

**Tests**:

- 仅 `embedding_row_id` 不同 → digest 相同。
- 任一 stable source/vector/model 字段变化 → digest 不同。
- 输入顺序变化 → digest 相同。
- 维度或 finite 检查失败 → 不生成可发布版本。

### Step 3: Add a semantic-map source generation contract

使用下一条 Alembic migration（预计在 `0024` 之后；如 head 漂移则重编号）新增独立的 course-scoped semantic-map source state，而不是复用含义更宽且删除路径不递增的 `courses.row_version`。

推荐 schema：

- `semantic_map_source_states(user_id, course_id, generation, updated_at)`，组合主键/外键绑定 course scope，`generation >= 1`。
- `semantic_map_versions.source_generation`，新版本非空；历史版本回填为 `0`，使其在新 freshness contract 下 fail closed，直到用既有向量显式重建。
- 可选 `source_fingerprint_version` 使用受限字符串并对历史版本标记旧 contract。

实现一个事务内 helper（放在 semantic-map 模块的轻量 state/repository 文件，避免导入投影/NumPy）：

- 新课程创建或显式 backfill 可幂等创建 generation 1；普通 semantic-map GET 不得为了补状态而隐式写数据库。
- active source 集合或 active embedding 集合改变时，在同一数据库事务中原子递增 generation。
- 定义并强制 canonical lock order：`course → semantic_map_source_state → affected document(s) → map/job rows`；activation 与 logical delete 都按此顺序取得锁，读路径使用同一顺序的 `FOR SHARE`/等价一致性读，避免 generation 更新与发布死锁或丢更新。
- active embedding rows 不允许在原 revision 上静默原地替换；现有 `replace_embeddings` 必须只服务于尚未 active 的候选 revision，模型/维度/向量集合切换必须经过 activation helper并推进 generation。
- 旧课程若缺 source-state，read/build 返回 `not_ready`，并带稳定原因码 `SOURCE_STATE_INITIALIZATION_REQUIRED`；只能由显式 backfill 补齐，不能把“缺行”当作 generation 1 直接发布。
- `ActivationService._switch()` 成功切换 active revision/model 后递增。
- `DocumentService.delete()` 在清空 active revision 的同一事务中递增；physical cleanup 不再重复递增。
- admin approval 只创建 preview/index job，尚未改变 active source，不递增。
- 若未来新增 corpus-role/review-status 或 embedding-set mutation，必须复用同一 helper；用测试保护这条扩展规则。

构建时记录 snapshot generation；发布短事务同时锁 course/source-state，并验证 generation 未变化，再执行当前已有的完整 fingerprint 与 point-count 检查。generation 是读路径的快速 freshness；完整 fingerprint 仍是发布路径防并发/向量变化的最终校验，两者不能互相替代。

**Tests**:

- 显式 backfill 的首次状态创建和并发 upsert 不丢更新；普通 GET 无写入。
- 历史 generation-0 map、source-state 缺失、空/不完整/坏 embedding 的 API 状态与稳定 reason code 都要有 schema/API tests；任何非 ready 状态都不能携带 points。
- 对 active revision 尝试静默 replace embeddings 会被拒绝或通过显式 activation推进 generation；不能产生“generation 未变、vector 已变”。
- logical delete 立即递增一次，即使 cleanup 稍后失败/重试。
- preview approval、失败 index job、physical cleanup 不误递增。
- build 期间 generation 改变 → candidate stale，current pointer 不替换。

### Step 4: Make ready-map reads point-sized, not vector-sized

重构 repository/service read path：

1. 在同一 read transaction 中按 canonical lock/read order读取 course、source state、current pointer 和 version metadata；至少取得能与 generation mutation 串行化的一致性快照。
2. 在加载 points 前比较 `version.source_generation` 与 current generation。
3. 不匹配则返回 stale 且不查询/序列化历史点。
4. 匹配后读取二维 points；使用 `COUNT`/约束核对 persisted point count，并在同一事务提交前再次确认 generation/version 未变（或使用等价的 repeatable-read/锁保证），消除 check→points 的 TOCTOU窗口。
5. points 查询同时绑定 current active document/revision/deletion epoch 的授权条件；GET 路径不得选择 `ChunkEmbeddingModel.embedding`、chunk full text 或重新调用 `source_fingerprint()`。

构建/发布仍可调用完整 `load_source()`。把“read metadata/points”与“load high-dimensional build snapshot”拆成命名明确的 repository 方法，防止后续回归。

前端将服务器 `bounds` 传给 `SemanticMapDeck`，以 bounds 计算 fit；不要再次 `points.map()` 生成两个临时坐标数组。处理零 span、resize 和 mobile canvas，并保持当前 Cartesian `OrthographicView`。

**Verify**:

- SQL instrumentation 证明 ready GET 不读取 vector 列。
- stale GET 在 points query 前结束；删除/revision mutation 与并发 GET 的 race test 证明不会返回已失效 point，且双重 generation/一致性读规则有明确实现证据。
- 945 点 warm local GET 做至少 20 次采样，记录 p50/p95、JSON bytes 和 query count；p95 目标 `<= 500 ms`，且不得比“直接读取同版本 points”的基准高超过 20%。若机器噪声使阈值不可判定，保存原始分布并 STOP，不得删掉性能 gate。
- 使用 server bounds 后初始视图仍能看到所有点，resize 后不丢失交互。

### Step 5: Repair contract/test drift and fresh-server acceptance

- 更新 backend schema、runtime validator、generated OpenAPI/TypeScript 和 semantic-map mocks，使 projection/source contract 版本一致。
- ready schema 继续要求 metadata 完整；stale/not-ready 不暴露 points。
- 为 Playwright 提供不复用已有 Vite server 的验收方式。推荐让 `reuseExistingServer` 仅在显式环境变量为真时开启，CI/acceptance 默认 fresh server；不要依赖人工记得杀旧进程。
- deck.gl unit test 继续 mock WebGL；E2E 则检查真实 canvas 加载、pan/zoom、选择、来源打开及无 page/console error。
- desktop/mobile Chromium 和 WebKit 都执行 semantic-map 主路径；WebGL 不可用时页面必须显示可理解的 renderer error/fallback，而不是空白区域。

**Verify**:

- Focused Python semantic tests、frontend semantic tests、generated-contract equality全绿。
- fresh-server semantic E2E 四个项目全绿；证据目录只保存测试截图/trace，不复制课程正文。

### Step 6: Revalidate against the real 945-point course without mutating retrieval

在专用 `study_agent_eval` 上：

1. 只记录 aggregate preflight：migration head、document/chunk/embedding/map counts 和 model dimensions。
2. 从 `0024` 升到新 migration；绝不把 integration fixture 指向该库。
3. 旧 generation-0 map 应安全变 stale。
4. 运行 semantic-map builder，仅消费现有 945 embeddings；不得运行 Index Runner或 embedding provider。
5. 核对新 map 945 点、有限 coordinates、相同输入重复结果、source generation/fingerprint contract 和 current pointer。
6. 重测 GET p50/p95、payload bytes、前端首次可交互时间和 pan/zoom frame sampling。

默认 `study_agent` 仍在旧 head 时，明确报告并在单独受控迁移步骤升级；不要因 preview 可用就假装所有本地库都已迁移。

隐私报告只写 aggregate 数字、版本 ID/算法版本和耗时，不写文档名、对象路径、chunk text、向量或用户资料。

## Verification gates

按从小到大执行：

```text
focused semantic-map unit/integration/API tests
focused semantic-map Vitest
make generate && generated diff review
make lint
make typecheck
make build
fresh-server Playwright: chromium-desktop/mobile + webkit-desktop/mobile
make test
make format-check
make security
make check (only after classifying known pre-existing blockers)
git diff --check
```

全套 Python 的已知 learning fixture 失败、17 个前置 format 文件以及 JPG security 报告必须分别记录；只有确认与本计划 diff 无关才能标为 pre-existing，不能写成“全绿”。

## Done criteria

- Phase 1 语义地图文件被完整审阅并形成可独立理解的改动集合，没有覆盖主题工作或 JPG。
- 等价 embedding row 重建不再制造假 stale；真实 source/vector/model 变化仍能阻止发布。
- active source activation/deletion 会原子推进 semantic-map generation。
- ready GET 不读取高维向量；stale GET 不读取或暴露旧点。
- server bounds 驱动初始 fit；945 点真实课程仍完整可用。
- v1/v2 test drift 消失，fresh-server 四浏览器项目通过或有明确、可复现的环境 blocker。
- RAG retrieval/citation 代码与行为无变化；没有新外部数据传输。

## STOP conditions

- `0024` 的本地文件与已应用 schema 不一致，且无法在不破坏 eval 数据的情况下确定安全迁移路径。
- 发现新的 active-source mutation 路径却未纳入 generation 事务。
- 快速 freshness 只能通过读取向量或降低删除/revision 授权检查实现。
- 测试配置将 destructive fixture 指向 `study_agent` 或 `study_agent_eval`。
- 执行需要重跑 Index Runner、重新生成 embedding、上传私有课程数据或改 RAG 查询行为。
- semantic-map 文件与用户主题改动无法安全分离；此时先报告冲突，不要 reset。

## Maintenance notes

source generation 是“快速失效信号”，source fingerprint 是“构建输入证明”。以后任何优化都必须保留这两个不同职责。Plan 018 才负责 durable build 状态；本计划不要用临时后台 task 或 API 内 fire-and-forget 掩盖生命周期缺口。
