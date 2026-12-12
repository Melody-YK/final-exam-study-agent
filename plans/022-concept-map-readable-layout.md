# Plan 022 — 让课程概念地图变得可读：分簇布局、边预算与概念优先视图

Status: IN PROGRESS (code complete and uncommitted)
Depends on: 014 (shares `knowledge_graph/service.py` and `KnowledgeGraphPage.tsx`)
Scope: 只改概念地图的呈现与边预算分配；不改数据契约、不碰 RAG 链路、不引入新依赖。

## 1. 问题（三个根因互相耦合）

用户反馈概念地图可用性/可读性过低。代码实证有三个根因，**只改一个不能解决问题**：

1. **坐标不携带信息。** `KnowledgeGraphPage.tsx` 的 `buildFlowGraph` 把资料和概念各按频次顺序
   填进固定 3 列网格（`columnGap=210`、`rowGap=104/94`、`graphWidth=690`）。节点相邻的唯一原因
   是排序相邻，与语义无关；`co_occurs` 边用 `straight` 连接任意两个概念，必然拉出横穿全图的斜线。
2. **画布被强制压扁。** `.knowledge-graph-workspace` 高度为 `min(650px, calc(100vh - 280px))`，
   配 `fitView` + `minZoom=0.28`，把约 690×1500 的内容压进 650px，实际缩放约 0.4，13px 标签
   渲染成约 5px。
3. **共现边在真实规模下基本不存在。** `service.py` 的装配顺序是
   `contains + primary_mentions + secondary_mentions + co_occurrence_edges` 再 `[:edge_limit]`。
   `secondary_mentions` 规模是 `O(概念数 × 资料数)`，会先把预算吃光。

   17 份资料、`node_limit=48`、`edge_limit=120` 时：
   - `available_edge_slots = 120 - 17 = 103`，`concept_limit = min(48-1-17, 103) = 30`
     → 实际只选出 **30 个概念**，不是 48
   - 17 条 contains + 30 条 primary = 47 条，剩 73 个名额
   - 73 个名额被 secondary mentions 填满 → **`co_occurs` 得到 0 条**

   图例里写着"概念共同出现"，但真实数据下画不出来；用户看到的其实是"资料↔概念"二部图——
   最容易变毛线球的图类型。测试里能看到共现边，是因为 fixture 只有 1–2 份资料。

## 2. 决策

| 决策点 | 选择 |
|---|---|
| 布局语义 | 按主资料分簇：用后端已有的 primary mention 确定每个概念的"主场资料"，同资料概念聚成一簇、带簇标签 |
| 后端边预算 | 给 `co_occurs` 保留确定性份额 |
| 默认视图 | 概念优先：默认只显示概念层与共现边，资料层一键展开 |

## 3. 约束

- **不引入新依赖。** `node_modules` 中不存在 dagre / d3-force / d3-hierarchy / elkjs / cytoscape
  （只有 `@xyflow/react` 自带的 d3-zoom/drag）。布局手写。
- **确定性。** 无随机数、无时间戳，排序键完备。
- **不改数据契约。** 未改动 `packages/contracts/openapi/openapi.json` 与生成的 TypeScript。
- **不碰 RAG。** 概念选择与 `ConceptEvidenceContext` 行为不变。

## 4. 已交付的改动

### 4.1 后端边预算 — `services/api/src/study_agent/modules/knowledge_graph/service.py`

新增常量 `CO_OCCURRENCE_EDGE_DIVISOR = 3`（已加入模块 `__all__`）。

边装配改为按层分配：

```python
contains_and_primary = contains_edges + primary_mentions
co_occurrence_reserve = min(
    edge_limit // CO_OCCURRENCE_EDGE_DIVISOR,
    max(0, edge_limit - len(contains_and_primary)),
)
all_structured_edges = contains_and_primary + secondary_mentions
structured_edges = all_structured_edges[: edge_limit - co_occurrence_reserve]
remaining_slots = max(0, edge_limit - len(structured_edges))
selected_co_occurrence_edges = co_occurrence_edges[:remaining_slots]
edges = tuple(structured_edges + selected_co_occurrence_edges)
```

- 保留额度永不吃掉主干：`contains` + `primary_mentions` 一定完整保留（前端分簇依赖它）。
- 结构化边用不完的余量会还给共现边。
- `truncated` 改为分别比较两个层，而不是比较总数。
- **未改动** `concept_limit` 的推导：实测 17 份资料 / `edge_limit=120` 下扣除保留额度前后
  都是 30，改它只增加回归面而无收益。
- **保持** `primary_mentions` 早于 `secondary_mentions` 的相对顺序；前端依赖
  "某概念的第一条 mention 边即其主资料"。

### 4.2 新布局模块 — `apps/web/src/features/knowledge-graph/graphLayout.ts`

不依赖 React 与 `@xyflow/react` 的纯函数模块，导出 `primaryDocumentByConcept`、
`conceptSizeTier`、`buildGraphLayout`。

- **分簇规则**：概念的第一条 `mentions` 边（`target` 为该概念）确定主资料；无 mention 边时
  回退到 `occurrences[0].document_id`；两者都无则归入"未归属资料"簇并排最后。
  注意 `occurrences` 被 `MAX_OCCURRENCES_PER_CONCEPT = 12` 截断，只能当兜底。
- **簇顺序**：按资料在 `graph.nodes` 中的顺序（等于后端 `document_rank`）。
- **尺寸**：统一卡片 176×58，簇内最多 3 列，簇头槽位与卡片同高——**资料卡片与簇标签可以互换
  而不移动下方的概念**，因此切换视图不会产生布局跳动。
- **打包**：shelf 行打包，目标行宽 `ceil(sqrt(总面积) × 2.2)`，短行居中。
- **资料节点也获得坐标**（占据各自簇的簇头槽位）；没有选中概念的资料同样获得位置。
- 课程节点居中于整个打包网格之上，`y = 0`。
- 不复制、不抖动、不发明节点。

### 4.3 页面接线 — `apps/web/src/features/knowledge-graph/KnowledgeGraphPage.tsx`

- `buildFlowGraph(graph, layout)` 改用 `buildGraphLayout` 取坐标；删除本地 `gridPosition`。
- 新增簇标题节点（`data.kind = 'cluster'`，`selectable/draggable/connectable = false`），
  **仅在 `nodeFilter === 'concept'` 时渲染**——资料卡片可见时由资料节点承担标签角色，
  避免双重标签。`onNodeClick` 忽略 `cluster` 节点。
- **默认 `nodeFilter` 由 `'all'` 改为 `'concept'`。** 资料与课程由既有 `visibleNodeIds`
  过滤逻辑自然隐藏，边因"两端可见才渲染"自动跟随，无需新增状态。
- 工具栏在概念视图下提示"资料层已折叠，切换到「资料」或「全部」可展开。"
- `toFlowEdge`：删除 `co_occurs` 的数字标签（权重保留在右侧详情面板），低权重共现边降低不透明度。
  **保留** `strokeDasharray: '5 4'` 与"无 markerEnd"（被测试断言）。
- 节点频次分档 `knowledge-node--major/standard/minor`，**只影响字号与边框，不改盒子几何**
  （几何统一才能保证打包精确）。分档按**全局**概念排名，使同一概念在不同簇中档位一致。
- **未改动** `GraphCanvas` 的交互 props 与 `fitView({duration: 240, padding: 0.18})`（被测试锁定）。

### 4.4 样式 — `apps/web/src/features/knowledge-graph/knowledge-graph.css`

- 新增 `.knowledge-node--major/standard/minor`、`.knowledge-graph-cluster-head(__label)`、
  `.knowledge-graph-toolbar__hint`。
- 顺手修复既有缺陷：移动端媒体查询内 `border-radius: ;` 是无效声明，已删除。

## 5. 验证证据（均已实跑）

**后端**
- `uv run pytest services/api/tests/integration/test_knowledge_graph.py -q` → **7 passed**
- `uv run pytest services/api/tests/integration/test_queries.py services/api/tests/unit/answering -q`
  → **60 passed**（RAG 非回归门）
- `uv run mypy -p study_agent` → **160 source files, no issues**
- `uv run ruff check` + `ruff format --check` → 通过

**前端**
- `NODE_ENV=development npx vitest run` → **26 files / 251 tests passed**
  （含新增 `graphLayout.test.ts` 14 项与页面新增用例）
- `npm run typecheck`、`npm run lint`、`prettier --check`、`npm run build` → 全部通过

**防回归强度（变异探针）**
把 `CO_OCCURRENCE_EDGE_DIVISOR` 临时改为 `10**9`（等价于旧行为）后重跑：
- `test_knowledge_graph_reserves_edge_budget_for_co_occurrences` → FAILED
- `test_knowledge_graph_keeps_co_occurrences_on_a_multi_document_corpus` → FAILED，
  报出 **`assert 1 >= 20`**：17 份资料的真实规模语料下，旧逻辑只产出 **1 条**共现边。
  恢复常量后两者均通过。这确认了新增用例确实是有效防回归，而不是恒真断言。

## 6. 环境阻塞（既有缺陷，非本计划引入，但影响验证覆盖面）

执行前需知悉；这些都会影响后续 executor：

1. **`npm test` / `vitest run` 大面积失败。** 204 个渲染型测试报
   `TypeError: React.act is not a function`。原因是执行环境的 `NODE_ENV=production` 让 vitest 把
   `react` 解析为 **production** 构建（`react.production.js` 不导出 `act`），而
   `@testing-library/react@16.3.2` 依赖它。`env -u NODE_ENV npx vitest run` 即为 251/251 全绿。
   **本计划的测试结果均在取消该环境变量后取得。**
2. **~~`npm run dev` 产出白屏~~ —— 同一个根因，仓库本身没有问题。** 浏览器报
   `ReferenceError: $RefreshReg$ is not defined`，dev server 返回的 HTML 中没有
   `@react-refresh` preamble。追查 `@vitejs/plugin-react` 后确认：它计算
   `skipFastRefresh = isProduction || command === "build" || hmr === false`，而
   `isProduction` 来自 `NODE_ENV`。**取消 `NODE_ENV` 后 preamble 立即被正常注入**
   （模块自带 `refresh-runtime.js`，并不需要 `react-refresh` 包）。与第 1 项是**同一个**
   环境变量导致的两个症状，不是两个缺陷。
3. **结论：这是执行环境（shell 预设了 `NODE_ENV=production`）的问题，不是仓库缺陷。**
   在第 1、2 项上都不需要修改仓库代码。本计划早期曾把根因误判为"`react-refresh` 缺失"，
   已更正。**后续 executor 请先确认 `NODE_ENV` 未被预设**（`echo $NODE_ENV`），
   否则会把两处环境假象当成代码 bug 去修。
4. **验收时端口 5173 / 5174 / 5175 均被占用**，当时的前端改用 5176。

## 6.1 浏览器验收与真实数据核验（2026-10-14 补充，已完成）

第 6 项的环境问题定位后，浏览器验收与真实数据核验都补做了：

**真实数据（真实 HTTP 调用，非 fixture）**
在本地 `study_agent` 库建模 12 份资料 / 36 个内容片段后调用
`GET /api/v1/courses/{id}/knowledge-graph?node_limit=48&edge_limit=120`：

| 指标 | 值 |
|---|---|
| documents | 12 |
| concepts | 35 |
| edges total | 120（= edge_limit） |
| `contains` | 12 |
| `mentions` | 68 |
| **`co_occurs`** | **40** |

40 恰为保留额度 `120 // 3`，被完整用满。对照第 5 节的变异探针（旧逻辑下同规模语料
只有 1 条共现边），**修复在真实 HTTP 路径上得到确认**。

**浏览器验收（Chromium，1600×1000）**
- 概念优先默认视图：35 个概念按主资料分成 12 簇，簇标签（资料文件名）可读，虚线共现边结构清晰。
- 「全部节点」视图：课程根节点在顶、12 张资料卡片作为簇头、概念在各自下方，
  连线基本垂直（资料→自己的概念），跨资料连线成为少数。
- 「仅看关联」视图：16 节点 / 9 边，完全可读。
- 期间修正一处参数：`CLUSTER_ROW_ASPECT` 由 `2.2` 改为 `1.5` 以匹配画布宽高比
  （约 990×650 ≈ 1.52）。原来的 2.2 让内容比画布更"宽"，宽度成为 fitView 的约束、
  纵向空间被浪费，标签实际只渲染到约 8px。改为 1.5 后同一画布内标签清晰可读。
  **这是本次让"可读性"真正成立的关键一步，旧布局与 2.2 版本都不成立。**

## 6.2 视觉改版与提密度（第二轮，已完成）

用户看过 EvoOntology 本体浏览器的真实界面后反馈：样式仍不像，且「信息量太少」。
据此做了第二轮改版。

**对齐参考图的结构性差异**

| 参考图做法 | 本次改动 |
|---|---|
| 画布全幅、面板浮在其上（左侧图例/过滤器，右上 Fit，右侧详情） | 删除工具栏横条与网格分栏，改为 `.knowledge-graph-workspace` 相对定位 + `.knowledge-graph-panel` 浮层 |
| 节点是小胶囊而非大卡片 | `CARD_WIDTH/HEIGHT` 176×58 → 140×34，圆角改 pill，去掉卡片阴影 |
| 图例带计数 | 图例分「节点 / 关系」两组，逐项显示计数 |
| 详情面板是字段表 | `.knowledge-graph-fields` 改为 label-value 表，新增「主资料」行 |

**尺寸变化**：画布 988×648 → **1318×772（+58%）**；单簇占地 608×186 → 472×136（约 **-43%**），
配合 `MAX_CLUSTER_COLUMNS` 3 → 4。

**期间修掉两个真实缺陷**

1. **`fitView` 在图层切换后不重跑。** 原实现只在 `viewMode` 变化时重新适配。从「概念」切到
   「全部」会加入课程与资料节点，而它们位于当前视口**上方**，导致课程节点溢出画布
   （实测 `worstOverflow.top = 26.1`）。改为按「渲染节点集合签名」变化重新适配；
   修复后两个视图实测均为 `top: -58`（完全在画布内）。
2. **`fitView` 在节点被测量前执行。** 给所有节点补 `initialWidth`/`initialHeight`，
   让 React Flow 无需等待 DOM 测量即可算出正确边界。

**一个必须跟着画布走的参数**

`CLUSTER_ROW_ASPECT` 依次取过 2.2 → 1.5（画布 1.52）→ 1.7（画布 1.71）。该参数**必须匹配当前
画布宽高比**，否则一个轴被浪费、`fitView` 会缩得比必要值更小，标签随之不可读。

**明确放弃的做法**

未把画布缩进到两块面板之间的自由区。实测那样可用面积会从 1017k px² 掉到 528k px²，
标签尺寸下降约 28%；全幅 + 浮层能多出约 39% 的标签尺寸。代价是左右各约 28% 宽度被面板覆盖
（可平移查看），这与参考图自身的行为一致。

**已知遗留**

- ~~面板覆盖内容。缓解靠平移；彻底解决需要「面板可折叠」。~~ **已在 6.3 完成**（两侧浮层可收起）。
- ~~「仅看关联」视图空白偏多~~ **已在 6.3 移除**：硬过滤被「淡化」取代，不再有筛选后的稀疏视图。
- 本轮改动了未提交的主题文件 `apps/web/src/styles/tokens.css`：把两处选择器里的
  `.knowledge-graph-toolbar` 换成 `.knowledge-graph-panel`，否则主题的阴影与描边宽度
  对图谱外壳失效。

## 6.3 第三轮：聚焦淡化、浮层可收起、密度再提（2026-10-14，已完成）

**交互**

- **聚焦＝淡化，不再隐藏。** 删除 `viewMode`（`all`/`related` 硬过滤）与详情面板的「仅看此节点关联」。
  改为 `focusMode: 'focus' | 'all'`：选中节点 `is-selected`、直接邻居 `is-related`、其余 `is-dimmed`
  （节点 `opacity 0.22`、边 `0.14`，均带 150ms 过渡）。淡化的节点**仍可点击**切换选中。
  初始 `selectedNodeId` 为 `null`：详情面板照旧回退到第一个可见节点，但画布在读者真正选择之前保持全亮。
- **左右浮层可收起。** 两个 30×30 贴边按钮分别控制控制面板与节点详情；收起后按钮回到画布角上，
  `fit` 按钮同步让位（`--kg-panel-inset/--kg-panel-gap/--kg-toggle-size` 统一驱动）。
  手机断点下面板回到常规流，按钮固定在画布两角。
- **详情面板新增「居中」。** `fitView({ nodes: [{ id }], padding: 0.6, maxZoom: 1.15 })`——单节点
  fitView 会一路顶到 `maxZoom`，因此显式压低上限。实测偏移 428px → 0px。

**密度**

- 胶囊 140×34 → **118×28**（课程 132×28）；`CLUSTER_COLUMN_GAP` 12→10、`CLUSTER_ROW_GAP` 8→6、
  `CLUSTER_GAP_X/Y` 16→14。
- **簇形状改为接近正方形**：`columns = clamp(ceil(sqrt(概念数)), 1, 4)`。此前「一行铺满」的簇让打包结果
  远宽于画布，fitView 被宽度约束、高度被浪费。
- `CLUSTER_ROW_ASPECT` 1.7 → **1.5**（该参数决定 shelf 打包的目标行宽，必须与画布宽高比同向）。

**实测（Chromium，1600×1000，画布 1318×772 ≈ 1.707；12 份资料 / 36 概念 / 132 边）**

| 场景 | 内容宽高比 | 缩放 | 标签实际字号 |
|---|---|---|---|
| 概念视图（改前） | 1.527 | 1.281 | 14.09px |
| 概念视图（改后） | **1.722** | **1.387** | **15.26px** |
| 全部节点（改后） | 1.465 | 1.193 | 13.12px |
| 1440×900 概念视图（改后） | 1.722（画布 1.723） | 1.218 | 13.40px |

不均匀语料（8 份资料、每簇 1–8 个概念）对照：簇形状改动前 11.14px → 改动后 **13.46px**。
两个语料上标签分别 **+8.3%** 与 **+21%**。

**浏览器核验（读真实 DOM，不是 fixture 断言）**

- 聚焦：`selected = [线程]`、`related = [进程, 调度, 资料分组 01/02/03]`、`dimmed = 42 个 @0.22`；
  边透明度只有 `1` 与 `0.14` 两档。
- 居中：选中「工作集」后与画布中心距离 428px → 0px；被淡化的节点点击后正常变为 `is-selected`。
- 收起：两侧浮层与按钮显隐、`fit` 让位均正确；深色主题（深夜暗色）下淡化层级同样成立。

**已知遗留（本轮未解决）**

- 手机断点（390×844）画布 360×420，画布宽高比 0.857 与内容 1.722 相差过大，fitView 后标签仅约 4.2px。
  要修需要移动端专用策略（不 fit 全图、或抬高 `minZoom`），本轮未做。
- 首次打开时第一个簇仍会被左侧浮层遮住一部分；缓解手段是本轮的收起按钮与平移。

## 6.4 第四轮:概念预算「显示更多」(2026-10-15,已完成)

**问题**:课程实际有 69 个概念,但前端固定以 `node_limit=48&edge_limit=120` 请求,后端推导
`concept_limit = min(48-1-12, 120-12) = 35`,画布只显示频次 top 35;面板底部的「已聚焦核心概念」
徽标只是截断标记,没有展开途径。

**方案**:加「显示更多」开关,按接口上限重新请求(`node_limit=100&edge_limit=300`)。
**不改后端契约、不改数据契约**——接口本就支持这两个查询参数,上限即 `MAX_GRAPH_NODES=100` /
`MAX_GRAPH_EDGES=300`。

**实现**

- `knowledgeGraphApi.ts`:请求参数改为 `{ expanded, signal }`;核心(48/120)与展开(100/300)两套限额常量。
- `KnowledgeGraphPage.tsx`:`expanded` 状态 + 查询键 `['knowledge-graph', courseId, 'core' | 'expanded']`,
  配 `placeholderData: keepPreviousData`——展开请求期间画布保持当前内容,不闪加载态;
  `KnowledgeGraphViewer` 新增可选 `expansion` prop(admin 只读视图不传,行为不变)。
- 截断标记:核心视图仍是「已聚焦核心概念」;展开后若仍截断(来源位置 12 条/结构化边预算等次级截断),
  改显示「已达接口上限」。按钮文案「显示更多」/「只看核心概念」。
- **画布跟随新布局(本轮修掉的真实缺陷)**:`GraphCanvas` 的坐标对账原本无条件保留上次坐标
  (用于保留手动拖动)。展开会让整个打包网格重排,存活节点因此停在过期坐标上、与重新排布后的
  节点/簇头互相压叠。改为「目标坐标与上次渲染不同(即布局移动了该节点)时跟随布局,否则保留
  现有坐标(含拖动)」。
- 样式:`.knowledge-graph-truncation` 行(徽标 + 开关)。

**验证**

- 单测:前端 26 文件 / **260 通过**(新增 4 个页面用例与 1 个 API 用例);typecheck / lint / build 通过。
- **双变异探针(先证明防线有效)**
  1. 单测:临时关闭「跟随布局」→ `moves surviving nodes onto their expanded layout coordinates`
     失败,实测存活节点停在 `{x:9,y:106}`(核心坐标)而不是新布局 `{x:65.5,y:106}`;恢复后通过。
  2. 浏览器:同一处关闭 → `knowledge-graph-visual.spec.ts` 的节点压叠断言在真实 DOM 报出
     **22 组压叠**(概念 14、簇头 8);恢复后为 0。
- e2e:重建的三个 spec 全部通过——`kg-final-check.spec.ts`(交互验收:展开/收起、聚焦淡化、浮层收起)、
  `kg-real-check.spec.ts`(真实规模:12 资料 / 69 概念,核心 35 → 展开 69)、
  `knowledge-graph-visual.spec.ts`(几何与视觉:控件无重叠、无裁剪、节点无压叠,三态截图)。
  为支撑真实规模,`tests/e2e/mockApi.ts` 新增 `knowledgeGraphScale: 'large'`(按真实语料形状生成
  12 文档 / 69 概念),并按查询参数返回核心(截断)/展开(完整)两套响应。
- 全量 e2e:`chromium-desktop` **38/38 通过**(全部 10 个 spec,含 auth-graph / visual / semantic-map);
  移动端断点下三个新 spec **5/5 通过**。WebKit 二进制仍未安装,未覆盖。

**e2e 同步(需知悉)**

- 上一会话提到的 `kg-final-check / kg-real-check / knowledge-graph-visual` 三个 spec 在**工作区中
  不存在**(全盘检索、git 历史、旧会话临时目录均无痕迹)。本轮按原用途重建并落盘。
- `auth-graph.spec.ts` 的图谱用例在本轮前已过期:仍引用已删除的「仅看关联」硬过滤;另有两处与
  当前 UI 冲突(资料层默认折叠使提及关系行不可见;详情面板「主资料」字段与来源位置对
  `调度算法.md` 存在精确文本歧义)。已按当前 UI 修正。
- `tests/e2e/playwright.config.ts` 新增 `PLAYWRIGHT_PORT`(本机 5173/5174/5175 被无关项目占用,
  本仓库固定在 5176);`visual.spec.ts` 的重叠检查抽到 `tests/e2e/visualChecks.ts`,并排除
  开发期专用主题切换器(悬浮 dev 工具条,非产品 chrome;它此前与 QA 底部输入框的重叠会让
  `visual.spec.ts` 永远失败——属既有问题,非本轮引入)。

**已知遗留**

- 展开后的次级截断(每概念来源位置上限 12、结构化边预算)仍不可展开,徽标以「已达接口上限」提示。
- 移动端(390×844)标签字号问题仍存(见 6.3「已知遗留」),本轮未处理。

## 7. 尚未覆盖 / 后续工作

- ~~浏览器级验收未完成~~ **已完成**，见 6.1。
- ~~真实数据验收未完成~~ **已完成**，见 6.1；本机仍无 `study_agent_eval`，
  用的是本地 `study_agent` 库自建的 12 份资料语料。
- ~~全量默认视图在 48 节点规模下仍偏密~~ 6.3 后「全部节点」视图标签 13.1px（原 12.2px）、
  概念视图 15.3px；若继续提升，可行的杠杆是画布高度（`.knowledge-graph-workspace` 目前封顶 650px）
  而不是布局算法。
- 手机断点下密度不可读（标签约 4.2px）：需要移动端专用策略，见 6.3「已知遗留」。
- 几何意义上的节点按频次缩放（会破坏打包精确性与断言可测性）——本次刻意不做。
- EvoOntology 式的版本对比 / 差异高亮 / 单文件离线导出——独立一轮工作。
- ~~概念截断无法展开~~ **已在 6.4 完成**：新增「显示更多」开关，按接口上限展开全部概念
  （真实规模验证 35 → 69）。注意展开后的次级截断（每概念来源位置上限 12、结构化边预算）仍不可展开。
- 按簇展开/收起（EvoOntology 的双击 Term）——仍未做；本轮只做了概念预算级展开，
  簇级折叠仍以「概念/资料/全部」分段控件代替。

## 7.1 本地验收数据

该轮浏览器验收使用独立的管理员和学习账号、含 12 份资料的演示课程及一门空课程。
在其他环境复验时使用隔离测试库和自制样本。

## 8. 非目标

- 不换图渲染库（不引入 Cytoscape / dagre / d3-force）。
- 不改语义地图 `features/semantic-map` 的任何行为。
- 不解决 Plan 014 遗留的 JPG 处置、formatter、fixture 等无关阻塞项。
- 不引入 LLM 关系抽取或本体层；概念与关系仍是计数投影。
