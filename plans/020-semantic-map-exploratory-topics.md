# Plan 020: 增加版本化高维探索性主题与分层标签

> **Executor instructions**: 聚类必须在高维派生空间完成，与 2D visualization projection 分开版本化；严禁在 UMAP 2D 坐标上聚类并把视觉岛屿当“知识真相”。主题只用于地图探索、筛选和标签，不得进入 Dense/BM25/RRF/rerank、EvidenceGate、citation 或学习掌握度逻辑。
>
> **Drift check**: 以 Plans 017–019 完成提交为基线，核对 active embedding model、source fingerprint/generation、map version API和 label layer contract。重新在只读 aggregate 模式下测量 embedding count、dimensions、content-hash duplicates；若数据规模/重复率或 sklearn/UMAP版本显著变化，必须重跑离线参数评估并更新阈值，不能直接沿用 2026-09-22 的 945 点结果。

## Status

- **Priority**: P1
- **Effort**: XL
- **Risk**: HIGH
- **Depends on**: 017, 018, 019
- **Category**: exploratory analytics / derived data
- **Planned at**: commit `8f3b3fb`, 2026-09-22 research baseline
- **Phase mapping**: Phase 3 topics and labels
- **Implementation status (2026-09-23)**: **IN PROGRESS**. Added an isolated pure pipeline in `services/api/src/study_agent/modules/semantic_map/topics.py`: finite/dimension/model validation, L2 normalization, stable `(embedding_model_id, content_sha256)` deduplication with fail-closed hash/vector collision detection, UMAP10, explicit `sklearn.cluster.HDBSCAN`, deterministic topic IDs, duplicate membership propagation, aggregate quality metrics, and conservative `ready`/`failed_quality`/`not_applicable` decisions. Added synthetic tests in `services/api/tests/unit/semantic_map/test_topics.py` (7 passing) and made `scikit-learn>=1.9,<2` a direct locked dependency. This slice does **not** yet provide the required evaluation harness, versioned topic/current/job tables, durable build/publish lifecycle, deterministic labels/hierarchy, topic API/UI integration, or real 945-point quality evaluation; it must not be marked DONE.

## Why this matters

Atlas 参考页面的关键视觉不是单纯“更多彩色点”，而是跨缩放层级出现的主题标签与可选择区域。当前按 document着色无法揭示跨资料的语义邻域。直接对 2D UMAP 做 HDBSCAN会把可视化畸变当密度结构；直接对 1024 维 raw embeddings聚类，在真实课程实验中约 69% 为 noise；重复页眉/模板又会制造虚假高密度。

调研对现有 945×1024 embedding 的只读、内存实验得到一个可用起点：

- 783 个 unique content/vector rows，162 个重复 rows；193 points位于31个 duplicate-content groups，最大组61。
- UMAP2 trustworthiness@15约 0.9455，适合 visualization；PCA2约0.74–0.75。
- 先按 `(embedding_model_id, content_sha256)` 去重，再 cosine UMAP 到 10D，随后 HDBSCAN，代表配置得到16 clusters、10.05% noise、UMAP10 silhouette 0.628、80% subsample ARI 0.9009、cross-seed ARI均值0.8667（范围0.8360–0.9000）。
- 更粗配置得到12 clusters、8.68% noise、silhouette 0.5939。
- 同一分组在 raw cosine空间的 silhouette仅约0.17–0.24，因此只能叫“探索性分组”，不能叫权威知识分类。

本计划把这套实验变成可版本化、可拒绝发布、可解释的本地派生资源。

## Algorithm contract v1

候选默认（最终必须由 Step 1评估 gate确认）：

```text
L2 normalize stored vectors
  ↓
deduplicate by embedding_model_id + content_sha256
  ↓
UMAP 10D
  n_components=10
  metric=cosine
  n_neighbors=30
  min_dist=0
  random_state=42
  transform_seed=42
  n_jobs=1
  ↓
sklearn.cluster.HDBSCAN
  metric=euclidean
  cluster_selection_method=eom
  min_cluster_size=10
  min_samples=10
  ↓
propagate unique-row membership/probability to duplicate chunk rows
```

版本必须记录：source generation/fingerprint、embedding identity、dedup contract、UMAP/sklearn versions、parameters/seeds、unique/input counts、duplicate groups、cluster/noise counts、quality metrics和 label algorithm version。

HDBSCAN可使用当前 `umap-learn` 间接依赖的兼容 sklearn API，但正式依赖和 lock必须显式验证；不要悄悄依赖可选 transitive behavior。

## Data model

建议增加独立资源，而不是把 cluster ID写进 `semantic_map_points`。所有表都必须显式绑定 `(user_id, course_id)`；topic membership还必须通过 `(document_id, course_id, user_id)`、`(document_id, revision_id)`、`(chunk_id, revision_id)` 组合外键绑定真实 source，不能只依赖 API 的 server-authorized filter：

- `semantic_topic_versions`
  - scope/source/model/version/parameters/status/metrics/counts/timestamps；组合 course/user FK；source generation/fingerprint和embedding model/dim identity必须是同一 scope的受限快照。
- `semantic_topics`
  - `(topic_version_id, topic_id)`、parent topic、depth、size、centroid/representative metadata、label、label method、top terms（bounded）、stability/quality flags；topic version scope FK必须覆盖 user/course。
- `semantic_topic_memberships`
  - topic version + `(user_id, course_id, document_id, revision_id, chunk_id)` scope、leaf topic ID nullable（noise）、membership probability、dedup representative hash；对 source 的组合 FK禁止跨课程/跨 revision串接。
- `semantic_topic_current`
  - course → published topic version pointer，使用 `(user_id, course_id, topic_version_id)`组合 FK。

不要存完整 chunk text或再复制 embedding。任何 centroid若存储为向量，必须论证用途、尺寸和删除策略；v1优先不持久化 centroid，只保存 representative chunk IDs和bounded terms。`label`、`top_terms`、representative IDs 都是私有课程的派生数据：普通 learner API 只返回必要的 opaque label/topic IDs，诊断/质量 metrics 与 bounded terms 使用同一 Principal scope、明确 retention，并默认只写 `.local/evidence` 的 aggregate/脱敏结果；不得写入普通日志、公开报告或跨租户缓存。

2D map version与topic version都引用相同 source generation/fingerprint，但可以独立重建/发布。API要返回二者的 compatibility；不兼容时 UI隐藏 topic mode，不能靠 chunk ID勉强拼接旧资源。

## Scope

**In scope**:

- 参数评估 harness和quality gate。
- 高维 dedup → UMAP10 → HDBSCAN pipeline。
- topic version/topic/membership/current schema和durable build lifecycle。
- deterministic、无外部服务的 labels；2–3层 topic hierarchy。
- Plan 019 color/filter/zoom label integration。
- quality/stability/coverage UI disclosure。

**Out of scope**:

- 在2D UMAP上聚类。
- LLM/Atlas-hosted topic naming、上传课程文本或embeddings。
- 把topic作为RAG prefilter、rerank feature或答案证据。
- 教师权威taxonomy、先修关系或学习掌握度推断。
- image multimodal topics（021后续再评估）。

## Implementation steps

### Step 1: Turn the research notebook into a reproducible evaluation harness

新建不输出正文/向量的本地评估脚本/测试工具，输入Principal/course/model，输出 aggregate JSON到 `.local/evidence/semantic-map/`：

- total/unique/duplicate counts。
- parameter grid每项cluster count、noise ratio、size distribution、UMAP10 silhouette、raw-space silhouette、subsample ARI、cross-seed ARI、runtime和peak RSS。
- dataset/source fingerprint和library versions。

固定一个小而明确的candidate grid；不要在生产build里自动调参。至少比较：

- recommended `min_cluster_size=10, min_samples=10`。
- coarser `20,5`。
- raw embedding与PCA50 baseline（作为reject evidence）。
- 禁止把UMAP2+HDBSCAN纳入可发布候选；可只作为负面对照记录。

发布quality gate建议（仅适用于满足样本下限的候选）：

- 对 `unique_count >= 20` 且至少两个非重复向量的候选，non-noise coverage `>= 75%`。
- cluster count在 `5..40` 且没有单cluster吞掉 `> 60%` non-noise points。
- 80% subsample ARI `>= 0.75`。
- three-seed mean ARI `>= 0.75` 且min `>= 0.65`。
- UMAP10 silhouette `>= 0.40`。

显式定义小样本/退化状态：

- `unique_count < 5`、all-identical、无法形成至少两个有效簇或 metric 不适用 → `not_applicable`，不发布 topic current，base map-only。
- all-noise、single giant cluster、NaN/undefined quality metric或样本不足以计算 ARI/silhouette → `failed_quality` 或 `not_applicable`（按原因码区分），不把 NaN 当通过。
- 只有所有适用 gate 通过才允许 `ready`；未达gate则topic version `failed_quality`，base map仍可用；禁止为了过gate手工隐藏noise或挑一次幸运seed。

### Step 2: Implement pure clustering and dedup modules

拆成可单测纯函数：

- finite/dimension validation and L2 normalization。
- stable dedup groups keyed by model+content SHA；额外验证同hash vectors一致，否则fail closed并记录collision/integrity code。
- deterministic stable input ordering。
- UMAP10 reducer。
- HDBSCAN result normalization：原始label重编号为stable topic IDs（按representative/hash排序），noise用null而非伪topic。
- duplicate membership propagation。
- metrics计算和quality decision。

不能通过cluster numeric label跨版本认同一topic；topic version ID是身份边界。跨版本对齐属于以后功能。

**Tests**: order independence、duplicate propagation、all-identical vectors、tiny N、all-noise、single giant cluster、non-finite、hash/vector mismatch、fixed-seed reproducibility。

### Step 3: Add versioned persistence and a recoverable build

从当前 migration head新增schema。复用Plan 018的claim/lease/fencing模式，但保持topic build独立状态：

- map job成功不要求topic成功。
- source generation变化可coalesce enqueue map和topic jobs，但两个current pointer独立。
- topic publish前再次验证source generation/fingerprint/model和membership count。
- quality failure保留metrics但不更新topic current。
- rebuild不得调用embedding provider。

明确保留/清理策略：current + 最近有限成功/失败versions；删除course/document依赖由scope FK和freshness保证。旧membership不得对new map version可见。

### Step 4: Produce deterministic local labels

v1不调用LLM。对每个leaf topic：

1. 从members当前active chunks的 section paths、document chapter names和normalized terms提取候选。
2. 去掉停用词、页眉模板、课程名重复词和过短/纯数字项。
3. 计算cluster内代表性：可用 TF-IDF/contrastive term frequency，输入限制为bounded tokenized text；不持久化正文。
4. label优先级：共同section heading > discriminative 2–4 terms > `探索分组 N` fallback。
5. 保存bounded top terms和representative chunk IDs，供UI解释“标签为何这样命名”。

层级：

- 首版最多2–3层。leaf来自HDBSCAN；coarse level可以对leaf representatives再聚类，或采用经过评估的coarser HDBSCAN partition。
- parent-child必须是membership集合上的真包含；如果两个独立partition无法形成包含关系，不得伪造树，先只发布一层。
- 每层labels有独立depth和zoom threshold。

label tests使用合成中英文课程片段，不放真实资料进repo。

### Step 5: Expose topics as optional compatible map metadata

API：

- map metadata返回compatible topic version summary、quality metrics和noise ratio。
- topic list包含IDs、parent/depth、label、size、bounded top terms/representative IDs，不返回topic全文。
- lightweight points可带leaf topic ID/probability或另取membership dictionary。
- filter按topic ID server-authorized并限定current compatible version。

UI：

- color mode：`资料 | 探索主题`；默认可根据产品测试决定，但首次出现需解释。
- noise点用neutral style，文案“未归入稳定分组”，不叫“其他主题”。
- zoom按depth展示labels；点击label应用topic filter，selection algebra不变。
- info panel显示“探索性分组”、算法版本、coverage/noise和“不会影响问答检索”。
- quality/current不兼容时隐藏topic mode并保留document map。

### Step 6: Human quality review without turning labels into truth

在真实945点课程上只保存 aggregate metrics 到受限 `.local/`；label/top-term/representative-ID 审阅只在本地授权界面或临时内存中进行，不写入仓库、普通日志、公开报告或最终对话。若确需保存审阅 artifact，必须先经过数据所有者批准并脱敏。


人工检查只报告 aggregate/脱敏结论，不复制标签或代表点 ID：

- label distinctiveness、fallback-label ratio和template-dominance ratio。
- 最大/最小 cluster 的 size/noise 分布是否显示 template artifact。
- duplicate group 对 cluster size 的贡献比例是否超过预设上限。
- low/mid/high zoom 的 label count、collision/occlusion rate。


- algorithm quality gates全过。
- 至少80% non-noise topics获得非fallback deterministic label（只报告比例，不输出 label 内容）。
- 人工review中没有任何topic被描述成课程权威taxonomy。
- duplicate propagation后相同content rows membership一致。

若标签质量不够，可改本地deterministic token/heading规则并重版本；不得临时调用外部LLM。

## Verification gates

```text
pure clustering/dedup/label unit tests
migration + topic repository integration tests
job lease/fencing/quality-failure integration tests
focused topic API/frontend tests
make generate
make lint
make typecheck
make build
fresh-server multi-browser semantic-map E2E
real 945-point aggregate evaluation harness
make test (classify unrelated known failures)
git diff --check
```

## Done criteria

- 高维topic pipeline可复现、去重、版本化，并记录完整参数/metrics。
- 只有通过quality gate且与current map source兼容的topic version可发布。
- 真实945点结果达到预设coverage/stability/silhouette边界，或诚实保持base map而不发布。
- UI提供分层label、topic coloring/filter和noise解释，明确称“探索性分组”。
- 无外部课程数据传输，无RAG行为变化。

## STOP conditions

- 唯一可得到“好看”clusters的方法是在UMAP2上聚类或关闭noise。
- quality metrics低于gate却要求强制发布。
- label需要把课程正文/embedding发往外部LLM/Atlas。
- topic membership被要求进入retrieval、rerank、citation或mastery。
- independent coarse/fine partitions不能形成真包含却仍要展示伪层级。
- dataset drift使2026-09-22参数实验不再代表当前数据且没有重跑评估。

## Maintenance notes

topic是derived exploratory metadata。未来若需要教师编辑标签，应另建用户/教师annotation版本，不能覆写算法version；如果需要跨version continuity，应做显式matching与置信度，而不是复用整数cluster ID。
