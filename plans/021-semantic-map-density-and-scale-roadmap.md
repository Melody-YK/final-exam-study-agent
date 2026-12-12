# Plan 021: 语义地图细粒度密度与规模化路线

> **Executor instructions**: 本计划不是为了复制 Atlas 截图而盲目增加点数。先用真实指标决定是否需要更细粒度 source、LOD 或新渲染栈；在 945 chunk 规模继续使用 deck.gl。所有新增 block/image 资源必须有明确语义声明、授权边界、成本预算和可回滚版本。
>
> **Drift check**: 对比 Plans 017–020 的实际 payload/frame/RSS/cluster evidence 与本计划阈值。若点数、设备、浏览器、embedding model或页面信息架构发生变化，先更新预算和 STOP 条件。不得因为参考截图“看起来更密”就跳过 profile。

## Status

- **Priority**: P1
- **Effort**: XL
- **Risk**: HIGH
- **Depends on**: 017, 018, 019；topic layer若纳入则还依赖020
- **Category**: scale / data granularity / performance
- **Planned at**: commit `8f3b3fb`, 2026-09-22 research baseline
- **Phase mapping**: Phase 3 scale and Atlas-like visual density
- **Implementation status (2026-09-23)**: **IN PROGRESS**. Added a privacy-safe pure aggregate audit in `services/api/src/study_agent/modules/semantic_map/granularity_audit.py` with explicit serialization allowlists, many-to-many block-to-chunk cardinality, dangling/cross-page/malformed/ambiguous reference counts, text/image/other counts, duplicate hash aggregates, bounded embedding storage/RSS/runtime estimates, and no source-bearing output. Added 8 focused tests; the semantic-map unit suite is 24/24. This slice does **not** yet implement occurrence versions/origin associations, frequency/coverage API, server-side LOD/payload splitting, true block/image embeddings, renderer spikes, or real-data profile evidence; it must not be marked DONE.

## Why this matters

参考 Nomic Atlas 的视觉密度来自其数据规模、层级资源和大规模 renderer，不能通过随机复制 945 个 chunk 点诚实重现。本项目真实语料为：17 documents、699 pages、945 chunks/embeddings、5,972 revision blocks，其中3,618 text-bearing blocks、2,337 image blocks、2,963 unique text blocks；所有 text blocks均能映射到chunks，且存在11个多chunk引用。

因此有三条不同路线：

1. **Block occurrence frequency/coverage overlay**：同一个 chunk 的语义坐标由多个 page/block occurrence继承；这只能表达结构引用频率/覆盖，不会诚实地产生更多独立语义空间点。
2. **True block embeddings**：为约2,963 unique text blocks建立独立、版本化embedding与projection；occurrence与多chunk映射仍需单独建模，成本和数据生命周期显著增加。
3. **Image/multimodal points**：2,337 image blocks需要视觉embedding或可信 caption pipeline，不能用文本chunk坐标冒充。

本计划先做测量和低成本 Atlas-lite；只有真实需求与预算通过，才进入更细粒度 embedding 或 Arrow/quadtree/Deepscatter。

## Baseline decisions

- 945 chunks足够交付 selection/search/topic overlay；不为截图密度新增伪点。
- block occurrence expansion不是“更多独立空间点”：由于已知存在 block→multiple chunks 的多对多引用，必须建模 `occurrence_id`、`origin_chunk_ids[]` 和 `semantic_origin=chunk_inherited`，并同时提供 deduplicated occurrence count 与 frequency/coverage overlay；不能假定每个 occurrence 只有一个 origin chunk，也不能把重复共点次数解释成语义密度。
- 若发布 occurrence layer，选择回到 origin chunk 集合；不可唯一映射时显示多个受权 source，不擅自选一个。相同坐标共点允许 stable alpha/aggregate glyph，但不得用 jitter制造空间分离。
- occurrence expansion只能作为可选 frequency/coverage overlay，而不是 Atlas-like 独立语义云；每行必须带 `granularity=block_occurrence`、`semantic_origin=chunk_inherited` 和完整多对多 origin IDs，UI明确说明“继承所属chunk坐标”。
- true block embedding是独立 build/model/cache/source fingerprint，不修改现有 chunk embeddings，也不改变 RAG输入；本计划只允许本地离线 embedding inference，不能把 block 文本发送到外部 provider。

- image points单独标记 `modality=image`；没有可用的本地离线 multimodal model/pipeline时不发布。
- Deepscatter官方仓库描述其 Arrow Feather + custom quadtree + WebGL方案面向“over a billion points”；这不是945点的默认选择。
- 2D layout因新增点层级可能旋转/漂移；用户 selection/tags不能绑定裸 XY。若需要跨版本动画，使用 ID-based matching/Procrustes，并允许无匹配时直接跳变。

## Scale budgets and trigger thresholds

每次 profile使用 production build、fresh browser，并明确记录 DPR、CPU/GPU class、浏览器版本、冷/暖启动和真实压缩传输；当前 Playwright mobile 只是小 viewport/touch 模拟，不能单独证明低端真机性能。至少使用 Chromium desktop、WebKit desktop和一台真实/可复现的低端移动设备或明确标记 `not covered`：

- initial map payload compressed `<= 1.5 MiB`，uncompressed JSON `<= 8 MiB`。
- parse-to-first-render p95 `<= 1.0 s`，time-to-interactive p95 `<= 2.0 s`。
- pan/zoom frame p95 `< 32 ms`，长任务 `> 250 ms` 不超过每30秒一次。
- search/filter response p95 `< 150 ms`（warm local data）；detail/preview p95 `< 500 ms`。
- benchmark档位使用 1k/10k/30k/100k/1M synthetic points；这些不是 deck.gl/Atlas 的硬边界，只有目标设备上的 payload/frame/RSS/picking failure 才触发下一层方案。

触发规则：

- 若实际 current map `< 10k` 且目标设备预算通过：不引入 tile/Arrow/新 renderer。
- 任一 benchmark 档位出现可重复预算失败：先做 server-side facets、量化 viewport/zoom LOD、detail-on-demand和compact typed response；不能按点数自动切换。
- 需要 LOD 时，viewport 请求必须对 zoom/viewport 做固定量化（tile/zoom bucket + overscan），在 interaction-end debounce并支持 AbortSignal；cache key不得使用每个浮点 viewState。selected/overlay IDs必须以 by-ID pin rows或独立查询强制返回，不能因低 zoom representative sampling消失。
- payload/frame/RSS仍失败且 prototype证明安全/兼容后，再评估 Arrow binary chunks/quadtree；先做小型 prototype和浏览器兼容 gate。
- 百万级 synthetic scatter才可评估 Deepscatter/quadfeather，且必须证明 deck.gl/LOD不足、目标设备有证据、并通过许可证/分发审查。
- 任何阶段若 profile缺乏真实数据、清洁服务器或设备证据，状态为 `not covered`，不能写成“可扩展”。

## Scope

**In scope**:

- block-level data audit and occurrence-expansion prototype。
- point granularity/modality/source metadata contract。
- viewport/zoom LOD and payload splitting。
- projection version alignment/Procrustes research。
- true block embedding feasibility/cost/retention design。
- threshold-driven Arrow/quadtree/Deepscatter spike。

**Out of scope**:

- 随机复制、抖动、虚构点或用重复点掩盖数据稀疏。
- 直接接入 Nomic Atlas、上传私有课程数据、依赖不可自托管的服务。
- 改变 chunker、现有 embedding provider或RAG行为。
- 以 image caption猜测图像内容并当作课程事实。
- 在没有授权/成本审批时运行全量真 block/image embedding。

## Implementation steps

### Step 1: Establish a privacy-safe block/granularity audit

只输出 aggregate：

- document/page/block/chunk counts。
- text/image/other block counts。
- block→chunk cardinality、dangling/cross-page counts。
- unique content hash counts和预计embedding数量/存储/RSS/运行时间。

当前已知 baseline：3,618 text blocks、2,337 image blocks、2,963 unique text blocks、全部 text blocks可映射chunk、无 dangling/cross-page references。执行时重新验证，避免把旧数字当事实。

审计不得把课程原文、object key、用户资料或向量写进 repo/log/report。真实数据只在 `study_agent_eval` 做只读 SQL/受控内存计算。

### Step 2: Build a block-occurrence frequency/coverage prototype without new embeddings

在独立 derived response/version中，不把它称为更密的 semantic point cloud：

- 根据 revision block 的真实引用关系建立 stable `occurrence_id` 与 `origin_chunk_ids[]` 多对多关系；不能假定每个 occurrence 只有一个 origin chunk。
- 每个 occurrence 引用所属 chunk 集合的 map coordinate，带 `granularity=block_occurrence`、`semantic_origin=chunk_inherited`；若 origin chunks 坐标不一致，显示受控 aggregate/coverage metadata，不擅自选一个坐标。
- 保存 block ID/page/section/locator 只作为受权定位索引；不复制正文。相同坐标共点用 stable alpha/aggregate glyph，不能 jitter制造空间分离。
- UI区分 `unique_occurrence_count`、`coverage_count`、`frequency`；frequency/coverage是结构引用统计，不是语义密度或独立相似度。
- selection回到 origin chunk 集合；不可唯一映射时显示多个受权 source。低 zoom可显示 coverage overlay，高 zoom可显示 occurrence glyph，但默认 base map仍是 chunk points。

验证：

- source generation/map version兼容。
- occurrence删除/revision变化 fail closed。
- 多对多映射、同坐标共点、origin chunk缺失和跨scope引用都有 integration tests。
- 用真实945点对比 payload/frame/可读性；若仅增加视觉噪声或把引用频率误读为空间密度则不发布。

### Step 3: Add server-side LOD and payload splitting before changing renderer

按 map version + **量化后的** zoom/tile/viewport提供：

- overview aggregates/representative points。
- viewport query bounded point rows，带固定 overscan。
- page/section/document facets independent of all points。
- detail/excerpt on demand（019 contract）。

交互期间不按每个浮点 viewState发请求：对 zoom/viewport固定 bucket，interaction-end debounce，支持 AbortSignal和稳定 cache key；selected/overlay IDs通过 pin-by-ID rows或独立查询强制返回，即使低 zoom representative sampling不包含它们。LOD必须稳定：同一 version、量化 viewport、zoom和filter输入得到相同 row order/representatives；不能用随机采样。server-side selection/overlay仍以 chunk/revision ID为准。

对每个 LOD resource记录 `lod_level`, `source_version`, `total_count`, `returned_count`, `truncated`, `quantized_viewport`。如果当前945点 profile不过预算，先只做 payload split，不引入数据库空间索引或新 binary format。

### Step 4: Evaluate true block embeddings as a separate product/resource

仅当 block occurrence不满足研究/用户目标时，写一份成本评估并在专用环境做小样本 prototype：

- embedding cache key必须是 `(tenant_scope, embedding_model_id, block_content_sha256)`；不能直接复用现有跨用户全局 content-addressed cache。先选择 course/user-scoped cache，或完成带 source reference/refcount/tombstone/retention、删除清理和 timing-side-channel 风险评估的共享 cache；在此之前只做 synthetic/cost design，不处理真实 block 内容。
- source scope包括 revision/block ID/content hash/deletion epoch；block model/dim/contract独立记录。
- 先用本地离线模型对 unique text blocks embedding，occurrences引用 unique vector；统计 inference count、cache hits、存储、CPU/RSS、构建时间。
- 不允许外部 provider 或外部 endpoint；若仓库没有经安全/许可证/资源评估通过的本地模型，prototype只做成本设计，不处理真实 block 文本。
- 独立 projection/topic版本和publish pointer；RAG继续只读取原 chunk embeddings。
- UI文案区分“文本块语义位置”和“chunk语义位置”，不能把两者叠加成一个无标注云。

STOP/approval gate：若没有明确的性能/检索可视化收益、embedding成本预算和数据处理授权，不进入全量 build。

### Step 5: Defer image/multimodal layer until evidence and authorization exist

建立 image block inventory与缺失/权限状态的 aggregate report；不生成 captions、不上传图片。若未来要做：

- 选择已批准、许可证和资源边界明确的本地离线 multimodal embedding model；不允许外部 API。
- 独立 modality/model/version/source fingerprint。
- image preview必须沿现有 object authorization/deletion epoch。
- multimodal map可与text map并排/可切换，不把 image vector强行混入 text UMAP而不做metric calibration。
- 评估 text-image alignment和用户是否真的需要该层。

### Step 6: Projection continuity and large-renderer spike only when thresholds fire

如果需要在 rebuild/version之间保持视觉连续：

- 优先固定 reference reducer并使用 transform only when mathematically/quality safe；不实现伪 partial_fit。
- 对共同 stable IDs 做 Procrustes alignment，只对展示坐标做变换，不改变 semantic distances/cluster membership。
- 新旧点集合变化超过阈值时放弃动画并显示 version change。
- 记录 trustworthiness/continuity metrics。

只有规模阈值触发才做 Deepscatter/quadfeather spike：

- 生成 synthetic 50k/100k/1M points，先不使用私有数据。
- 评估 Arrow Feather、quadtree tiles、WebGL custom layers、browser memory、selection/detail bridge、WebKit fallback。
- 证明 API auth/filter/overlay contract能在 tile查询中保持；如果只能把安全逻辑放前端则拒绝。
- 任何 Deepscatter/quadfeather prototype/adoption 都必须通过许可证、商业分发和静态资源再分发审查；当前官方仓库许可证信息不能被“只是 spike”忽略，未完成法律审查时只允许 synthetic evaluation、不允许打包进产品。
- 只有在 deck.gl/LOD 对照、目标设备 evidence、安全桥接和 license gate 全部通过后，才可提出 renderer adoption；否则保留现有 renderer。

### Step 7: Real-data acceptance and rollback

每个 granular/LOD版本必须有：

- feature flag/default off。
- 每个 granularity/LOD 版本若使用 embedding cache，必须先解决现有全局 `(embedding_model_id, content_sha256)` cache 的租户与删除语义：选择 course/user-scoped cache，或设计带 source reference/refcount/tombstone/retention、删除清理和 timing-side-channel 风险评估的共享 cache；不能直接复用全局 cache 处理私有 block 内容。
- 任何 Deepscatter/quadfeather prototype/adoption 还必须通过许可证、商业分发和静态资源再分发审查；Apache/CC BY-NC-SA 等许可不能凭“只是 spike”忽略。
- aggregate performance/privacy evidence。
- fresh-server Chromium/WebKit desktop/mobile acceptance。

如果 block/image层失败，base chunk map和RAG保持可用；删除 derived rows不会删除 source chunks/embeddings。

## Verification gates

```text
privacy-safe aggregate audit
synthetic LOD/renderer performance harness
block occurrence integration and authorization tests
focused API/frontend/E2E tests for granularity toggle
production-build budget profile at current and threshold sizes
make generate
make lint
make typecheck
make build
fresh-server multi-browser acceptance
make test (classify unrelated failures)
git diff --check
```

## Done criteria

- 已用指标决定是否需要增加密度/LOD/新renderer，而非凭截图直觉。
- occurrence expansion若发布，所有点都标明语义来源并可回到 origin chunk。
- true block/image embedding若没有可用的本地离线模型、成本预算和授权，保持设计结论而不处理真实资料、不误称完成。
- 10k/30k/100k阈值下有真实或合成、可复现的性能证据。
- 任何 Deepscatter/Arrow adoption都有 deck.gl/LOD对照和安全桥接验证。
- base map与RAG随时可回滚且行为不变。

## STOP conditions

- 增密方案依赖随机复制、jitter、虚构语义点或把 chunk occurrence冒充独立embedding。
- 需要把私有课程数据传给 Atlas、外部embedding/LLM或未经授权的多模态服务。
- 真实 payload/frame/RSS预算尚未测量就引入Deepscatter/quadtree/Arrow。
- tile/LOD接口无法保持 server-side Principal/course/deletion/revision授权。
- image/text vectors未经metric/alignment验证就混合到同一 projection。
- 新粒度资源会改变 Dense/BM25/RRF/rerank/citation或覆盖用户未提交改动。

## Maintenance notes

Atlas 的“百万点”能力是规模产品事实，不是本项目945点的验收标准。每次规模增长都重新评估；不要把 Nomic 的 hosted map、模型或私有部署能力写成已确认的本地依赖。所有点必须能回答三个问题：它代表什么、来源版本是什么、用户点开后由哪个授权链路负责显示原文。
