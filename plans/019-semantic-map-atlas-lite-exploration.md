# Plan 019: 交付 Atlas-lite 多层探索、选择与检索落点

> **Executor instructions**: 本计划优化的是“理解和操作地图”，不是通过伪造更多点复制参考截图。保留当前 React/TypeScript/Vite/TanStack Query/deck.gl 技术栈；在 945 点规模下不要引入 Deepscatter、Arrow tile server 或另一个 UI 框架。所有 search/filter/overlay 数据必须由 Principal-scoped API 授权，不把前端筛选当权限边界。
>
> **Drift check**: 以 Plans 017–018 完成提交为基线，检查 semantic-map response 是否已分离 freshness/build、server bounds 是否可用、QA `QueryResponse.id` 与 retrieval trace/snapshot 是否仍存在、`WorkspaceNavigation` 是否仍有 5 个移动入口。若 retrieval trace schema、QA turn UI 或导航已经重构，先更新 endpoint/deep-link 设计和测试定位，不要复制旧行号。

## Status

- **Current implementation**: search, document filtering, bounded multi-select, authorized point detail, QA deep-link, final retrieval overlay, persisted round provenance, anchor/retrieval source flags, JSONB section filtering, and overlay URL-state retention are implemented and tested. Retrieval ordering and citation behavior remain unchanged.
- **Remaining acceptance**: desktop lasso/cherry-pick, zoom-dependent labels, WebKit E2E (local Playwright WebKit executable unavailable), and real-device performance evidence remain not covered. Fresh-server Chromium desktop/mobile E2E passes 6/6 with an app-owned first-render `data-renderer-ready` gate, search/filter/source-preview/QA-overlay scenarios, and page/console error assertions. The plan remains `IN PROGRESS` until the remaining gates are run or explicitly closed as not covered.

- **Priority**: P0
- **Effort**: XL
- **Risk**: HIGH
- **Depends on**: 017, 018; retrieval-provenance prerequisite in Step 0 before stage-level query overlays
- **Category**: product / frontend / read-only retrieval observability
- **Planned at**: commit `8f3b3fb`, 2026-09-22 research baseline
- **Phase mapping**: Phase 2 user experience

## Why this matters

当前页面只有一层按文档着色的 `ScatterplotLayer`、静态图例和单点详情。它能证明坐标可渲染，却无法完成 Atlas 参考页面的核心工作：在密集点云中搜索、过滤、形成选择、切换颜色含义、看到查询候选落点，并在不同缩放级别获得合适的信息密度。

官方 Atlas 文档支持借鉴的产品语义包括：整个 dataset 的 interactive map、附近点通常语义相似但 XY 轴无实际含义、search/filter、selection/tagging、zoom 后更细主题，以及 map 作为 dataset 的派生资源。它不构成本项目上传私有课程数据或采用 Atlas 托管的理由。

本计划做“Atlas-lite”：在现有 945 chunk 点和 deck.gl 上建立 selection-first 的探索体验。主题标签依赖 Plan 020，可先以 document/section labels 提供层级信息；retrieval overlay 只读取已经持久化的候选，不重跑或改变检索。

## Product contract

### Selection algebra

前端维护一个明确、可测试的状态：

```text
visible = source points
  ∩ exact server-authorized search result IDs
  ∩ document filter
  ∩ page/section filter
  ∩ topic filter (when Plan 020 exists)

selectionIds = explicit click/lasso/cherry-pick IDs
visibleSelection = selectionIds ∩ visible
hiddenSelection = selectionIds - visible
highlighted = retrieval overlay IDs ∩ visible
```

规则：

- filter 改变不静默永久删除 `selectionIds`；`hiddenSelection` 显示计数并可一键清理/恢复。
- search result、selection、retrieval candidate 是三个独立集合，颜色/描边/图例不可混淆。
- 不把整套 selection IDs 放 URL：URL 只持久化小型非敏感 filter/resource state，并设置硬长度上限；selection 本体放 sessionStorage 或短期、Principal-scoped server selection resource，避免进入浏览器历史、代理日志和 referer。
- `selectionIds` 用 sessionStorage/短期 server resource时设置最大数量、过期时间、course/map-version绑定和清除策略；URL只保留小型 filters/query-id，永不写 chunk text、excerpt、selection array或私密 search body。

### Visual layers

按从底到顶的固定顺序：

1. optional density/background layer（低 zoom，仅在实测提高可读性时开启）。
2. base points（document 或 topic color mode）。
3. filtered/search dimming mask。
4. retrieval candidates（rank/route 编码）。
5. selected/hovered points。
6. zoom-dependent labels。

不把 UMAP XY 距离显示为精确分数，不画暗示因果/知识依赖的连线。

## Scope

**In scope**:

- 受权 exact text search 和 metadata filters。
- controlled deck.gl view state、fit/reset、zoom-level layer policy。
- click、multi-select、lasso/cherry-pick（在 desktop 与 touch 行为有明确降级）。
- document/section/page filters、selection summary、source preview。
- query retrieval overlay endpoint、QA deep-link、rank/route legend。
- document/section labels；Plan 020 topic labels存在时自动增强。
- 正常 desktop/mobile navigation access，不破坏现有五项移动底栏。

**Out of scope**:

- 用当前 query 文本重新执行 dense search；overlay 只读已存 trace/snapshot。
- 修改 candidate 数、RRF、rerank 或 citation。
- 自由文本 LLM 主题命名（020 也默认不做外部 LLM）。
- 用户永久 tags/annotations 的数据库写入；selection 在本计划先是 session/URL resource。
- 超大规模 tile/Arrow（021）。

## API design

避免继续把所有 excerpt 塞进首屏 payload。建议拆为四个 Principal-scoped 资源：

1. `GET /courses/{course_id}/semantic-map`
   - current version/build/freshness、bounds、facet counts。
   - 对当前 945 点可暂含轻量 point rows，但不含 excerpt、content hash、provider/model diagnostics；字段只含 opaque IDs、x/y、document/page/section keys、可选 topic ID。诊断 fingerprint/model identity移到受限 admin/diagnostic contract。
   - response envelope 必须明确 `total_count`、`returned_count`、`truncated`、`map_version` 与可选 continuation/LOD metadata；runtime validator 不得继续把 `point_count === points.length` 当作所有未来分页/LOD响应的普遍不变量。
2. `POST /courses/{course_id}/semantic-map/search`
   - body携带 exact local PostgreSQL search（chunk text/metadata）和 filters，避免把私密 query/section 放入 request-target、代理/API access log或referer。
   - 返回当前 map version 下的 bounded `(revision_id, chunk_id)` IDs、total、truncated；服务端做 query length/rate limit/statement timeout和日志脱敏；不用 embedding provider，不声称 semantic vector search。
3. `GET /courses/{course_id}/semantic-map/points/{revision_id}/{chunk_id}`
   - 以 `(revision_id, chunk_id)` 绑定当前 active revision 后返回 detail/excerpt/locator；原文仍走既有 SourcePreview endpoint。
4. `GET /courses/{course_id}/semantic-map/query-overlays/{query_id}`
   - 校验 QueryRun 与 course/user scope，读取其 RetrievalSnapshot/Trace/AnswerDependency。
   - **前置限制**：现有持久化只可靠支持 final evidence/cited overlay；要返回 `dense|lexical|rrf|rerank` stage/rank，先新增 retrieval provenance 资源，持久化所有 retrieval rounds、跨轮 final-fusion provenance和anchor来源。该前置不改变排序，只补可审计数据；在它完成前 overlay contract 只能声明 `cited/final_snapshot`，不能假装从最后一个 trace还原全链路。
   - 不返回 raw query、candidate text、完整 trace payload或 hashed chunk IDs。

如果保留单一 map response，必须先测量 payload，并仍提供 detail-on-demand；不要让 schema 强制 `point_count == len(points)` 阻止后续分页/LOD 演进。

## Implementation steps

### Step 0: Close the retrieval-provenance prerequisite before promising stage overlays

先审计现有 `QueryResponse`、retrieval rounds、`RetrievalSnapshotModel`、`RetrievalTraceModel` 和 final `AnswerDependencyModel` 的事实边界。当前 query 最多有多个 round，snapshot只保留最后一个 trace ID和最终 evidence；概念 anchor 也可能在 trace 之外并入候选，因此不能从历史行事后推断完整 dense/lexical/RRF/rerank provenance。

在不改变任何检索排序、limit、RRF、rerank或citation行为的前提下，新增只写 provenance 的持久化契约（例如 query snapshot rounds + candidate provenance + anchor source），并为旧 query 标记 `provenance_unavailable`。完成后才能把 stage/rank/route overlay作为 019 的交付；此前只交付 final cited/final-snapshot overlay。

**Verify**: 多轮 query、reranker fallback、anchor augmentation、旧数据和删除 invalidation 都有 integration tests；原有 RAG golden set/contract regression通过，证明新增记录不改变结果。

### Step 1: Establish interaction and performance fixtures

建立一个合成但 Atlas-like 的前端 fixture（约 1,000 点、多个 documents/sections、重叠 clusters），以及一个小型 API integration fixture。不得复制真实课程内容。

定义测量方法：

- map JSON bytes（compressed/uncompressed）。
- parse-to-first-render 和 time-to-interactive。
- pan/zoom 60 秒 frame-time sample；p95 frame time目标 `< 32 ms`，交互过程中不连续出现超过 250 ms 的 long task。
- search/filter-to-render p95 `< 150 ms`（数据已加载时）。
- hover/click detail p95 以本地 API `< 500 ms` 为目标。

测试性能时 production build + fresh browser；Vitest/jsdom 不作为帧率证据。

### Step 2: Split lightweight points from on-demand detail

修改 API schema/repository/client：

- 首屏 point 不含 excerpt/document_name 重复文本或 content hash；document metadata 用 deduplicated facets/dictionaries，diagnostic model/fingerprint字段不进入普通 learner payload。
- point detail endpoint在 server 侧重新确认 current map、active revision、deletion epoch、content hash。
- hover 默认只显示非正文定位 metadata；全文/quote只由显式 selection 调用既有受权 SourcePreview，避免扫过点云暴露正文或扩散缓存。
- detail Query key包含 course/map-version/revision/chunk；map version切换时清理旧 cache。
- 若保留旧 `SemanticMapResponse` 兼容期，新增 envelope version 和 `total_count/returned_count/truncated/continuation`，同步更新 `validateSemanticMapResponse`；不能继续让 `point_count === points.length` 阻塞分页/LOD。

保留 SourceViewer 的现有受权 preview API，不复制全文到 map contract。

**Tests**: deleted/revision-changed chunk detail fail closed；跨用户 query/map point返回 404；快速 hover会 cancel/debounce；payload 至少比当前每点重复 excerpt方案减少 30%。

### Step 3: Add exact search and faceted filters

后端 search：

- 仅搜索当前 map version关联且仍 active/authorized 的 chunks。
- 使用现有 PostgreSQL 能力或 bounded normalized text search；避免为 945 点引入外部 search engine。
- query min/max length、limit、stable ordering、total/truncated明确。
- filters 支持 document IDs、section key、page range；所有 ID重新按 principal/course授权。

前端：

- toolbar 变成搜索框、document/section filter、结果计数、clear controls和 active-filter chips。
- document legend改为可操作 filter list，并提供 text label，不只靠颜色。
- search result点高亮，非结果点 dim但不一定从图层卸载；选择逻辑按 selection algebra工作。
- 无结果、truncated、网络失败和 stale version有清楚状态。

**Accessibility**: search/filter controls有 label和键盘操作；提供与地图同步的 selected/results列表，让无法使用 canvas 的用户仍可打开 detail/source。

### Step 4: Move to controlled view state and zoom-dependent layers

`SemanticMapDeck` 改为 controlled `viewState`：

- server bounds初始化/“适应全部”按钮。
- selection/search result可 fit bounds，保留用户手动 viewport直到显式 reset。
- resize observer 重新计算 viewport但不意外跳回全图。
- zoom policy集中成纯函数并测试，例如：低 zoom 小点/稀疏标签，中 zoom section labels，高 zoom完整点和选中 detail。
- points使用 immutable/precomputed accessors或 typed arrays（若 profile需要），避免每 render 重建 layer data/color maps。
- density layer只有在 A/B screenshot与 frame profile证明改善低 zoom readability时启用；否则保持 points。

Labels：

- Plan 020 前使用 deterministic document/section representatives；冲突消解/最大 label数由 zoom定义。
- label可点选对应 filter；不宣称 section label是模型主题。
- Plan 020 后按同一 layer contract接入 hierarchical topic labels。

### Step 5: Implement selection, lasso, and touch-safe behavior

先交付 click/toggle multi-select与结果列表，再实现 desktop lasso/cherry-pick：

- selection只存 IDs，不复制 point objects/excerpts。
- lasso用 deck.gl picking/屏幕 polygon，结果与 visible set求交；限制一次最大 selection并显示数量。
- desktop 修饰键 additive/subtractive；提供可见按钮以避免只能记快捷键。
- mobile 不强求精细 lasso；使用 tap toggle + result list + clear/select-visible action。
- selection summary显示 documents/sections/topics聚合，可逐项移除并打开 source。

若 lasso实现导致明显 frame regression或触摸冲突，可在本计划中作为 desktop-only progressive enhancement，但 click/multi-select/result list 是必交项。

### Step 6: Add an authorized retrieval overlay

后端 overlay endpoint：

- 以 `query_id` 为输入，不接受 client-supplied raw trace ID作为授权依据。
- QueryRun 必须属于 principal/course；snapshot/trace/dependencies再做组合 scope核对。
- 在 provenance prerequisite完成后，stage ordering仅展示持久化事实：各 retrieval round、final-fusion provenance、anchor来源和最终 cited evidence；不得用“rerank→fused→dense/lexical”的 UI顺序猜测跨轮事实。
- candidate chunk若不在 current map version，返回 `missing_count` 而不是泄露历史点。
- score仅用于该 stage内部视觉编码；不同 route score不做跨类型数值比较。
- 原有 `/workspace/.../lab` 哈希 chunk ID endpoint保持不变；地图用新的受权 exact-ID endpoint。

前端：

- QA 每个已完成 turn增加“在语义地图中查看”链接，导航到 `/semantic-map?query=<opaque-query-id>`；URL不携带 query text或selection IDs。
- map加载 overlay后 fit candidates；只有 provenance available 时显示真实 stage/rank legend并允许切换，旧 query/缺 provenance 只显示 final cited/final-snapshot及明确提示。
- overlay load失败不影响 base map；invalidated/deleted source显示缺失数量。
- 不从地图重新发问、不修改 QueryRun/RetrievalTrace。

**Tests**: cross-course/user query拒绝；deleted candidate不显示；reranker fallback stage正确；QA link保留 query ID；地图刷新/直接URL可恢复overlay。

### Step 7: Integrate navigation without breaking mobile layout

语义地图不能只藏在 Library快捷操作里。先把 desktop sidebar 与 mobile destinations 拆成两个明确 registry：desktop增加“语义地图”入口；mobile保持现有五项底栏不变，通过一个可访问的“更多/地图”二级入口进入语义地图，或把“概念地图/语义地图”收束为一个地图选择页（二选一必须在实现前定稿并有 UI test，不能同时留作实现者猜测）。不得压缩成难点击的六等分底栏。

保留 Library“查看语义地图”和 QA deep-link。所有离开 Notes 的入口继续遵守 unsaved-change确认。

### Step 8: Visual and black-box acceptance

用 real WebGL fresh-server E2E 验证：

- desktop：search、filter、zoom label切换、click/multi-select、lasso（若启用）、source preview、query overlay、URL reload。
- mobile：tap selection、filter drawer/result list、source preview、QA deep-link、viewport不横向溢出。
- Chromium + WebKit，light/dark theme（若主题功能已落地）。
- visual snapshots只使用 mock/synthetic数据；真实课程验收由人工浏览且不保存正文截图到仓库。

## Verification gates

```text
semantic API authorization/integration tests
frontend reducer/selection/view-state unit tests
focused semantic-map + QA Vitest
make generate
make lint
make typecheck
make build
fresh-server Playwright on all four projects
production-build performance harness at ~1k points
make test (with unrelated failures classified)
git diff --check
```

## Done criteria

- 用户可搜索、按资料/section/page筛选、形成可撤销选择，并从键盘可访问列表打开来源。
- view state稳定，低/中/高 zoom信息量有明确策略，labels不遮满画布。
- QA已完成查询可通过受权 endpoint在地图上显示候选/最终引用落点，且不重跑/修改 retrieval。
- 首屏 payload去除逐点重复 excerpt/hash/诊断字段，detail按需授权加载。
- desktop/mobile有正常入口，未破坏五项移动导航可用性。
- provenance prerequisite完成后才承诺 stage overlay；否则明确只交付 final cited/final-snapshot overlay。
- 当前 semantic E2E 只验证 mock 页面外壳；完成标准必须新增 fresh-server、真实 canvas context/picking、pan/zoom、source preview、QA deep-link和 console-error assertions。Playwright 的 390px touch 模拟不能单独证明真实低端设备性能；设备预算不足时标 `not covered`。

## STOP conditions

- 实现需要把 query text/chunk text发往新外部服务。
- overlay只能通过削弱 QueryRun/course/user授权或修改 retrieval trace写入实现。
- lasso/labels导致 p95 frame time持续超过 32 ms且无法通过 layer/accessor优化修复。
- 为“像 Atlas”而复制、抖动或随机生成不存在的 semantic points。
- 需要把第 6 项强塞进移动底栏而没有可用的导航设计。
- Plan 017 freshness不再能保证 detail/overlay只指向 active source。

## Maintenance notes

UI文案必须持续说明：二维布局用于局部语义探索，XY轴和精确距离没有业务意义。Plan 020 的 clusters/topics 也是探索性分组，不得覆盖 query overlay 的实际 retrieval stage。
