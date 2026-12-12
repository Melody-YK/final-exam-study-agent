# Plan 023：全景知识图谱与课程本体词典分阶段落地

> Stage 1 已完成。Stage 2 最新六组发布定义达到 6/6，模型原稿为 5/6。流水线定义按两页课件补足。扩大样本尚待评估（见 9.8）。
> 执行方式：严格按 Stage 0 → Stage 1 → Stage 2 顺序，不跳步\
> 实施更新：2026-11-15\
> 依赖：Plan 014、Plan 022；保留 Plan 017–021 的语义地图独立链路\
> 设计基准：`output/design-directions/ontology-dictionary.html`\
> 在线原型链接仅保存在本地，仓库内可直接查看 [图谱工作区](../apps/web/src/features/knowledge-graph/KnowledgeGraphWorkspace.tsx)。\
> 目标执行者：不了解前序会话的后续模型或开发者。按本文档执行即可，不需要再读取会话记录。

---

## 0. 先读这一页：这份计划要完成什么

用户已经认可“全景图谱 + 本体词典 + 页码证据”的原型，并明确选择**完整分两阶段落地**：

1. **Stage 1：真实数据落地。** 在现有 React 页面中实现全景图谱、词典条目、证据面板和两种视图切换。此阶段只使用现有 API、学习单元和课件证据，不伪造定义、约束或语义关系。
2. **Stage 2：版本化词典补全。** 增加数据库、后台任务、模型生成、引用校验、版本历史和前端补全入口，让“定义、适用范围、学习前置、常见问法、使用约束、语义关系”成为可持久化、可恢复、可追溯的真实字段。

本计划不是继续修改独立 HTML，也不是只换颜色。最终交付物是 React + FastAPI + PostgreSQL 中可运行的完整功能。

### 0.1 后续执行者最容易做错的三件事

- **把原型里的演示文案当成真实数据。** 原型中的“流水线”“动态流水线”等词条内容只是设计示例，不能直接写进生产数据库或前端常量。
- **为了快速得到完整界面而让模型直接输出页码和引用。** 必须沿用“模型只给 `S1/S2` 短句柄，服务端映射真实证据”的方式。
- **重写当前知识地图。** 当前项目已经有 React Flow、确定性分簇布局、边预算、搜索、聚焦、学习状态和原文预览。本计划必须增量重组，不能推倒重来。

### 0.2 一句话架构决策

**保留现有确定性知识图谱作为课程骨架，在其上增加可切换的词典视图；模型生成的词典只作为独立、版本化、可失效的补全层，永远不改变 RAG，也不替代统计图谱。**

---

## 1. 已核实的当前实现与边界

### 1.1 前端现状：已有能力必须保留

核心文件：

- `apps/web/src/features/knowledge-graph/KnowledgeGraphPage.tsx`
- `apps/web/src/features/knowledge-graph/graphLayout.ts`
- `apps/web/src/features/knowledge-graph/knowledgeGraphApi.ts`
- `apps/web/src/features/knowledge-graph/knowledge-graph.css`

当前已经实现：

| 已有能力 | 当前实现位置 | 新计划如何处理 |
|---|---|---|
| React Flow 画布、缩放、平移、节点选择 | `KnowledgeGraphPage.tsx` 中 `GraphCanvas` | 保留 `@xyflow/react`，拆成独立组件，不换库 |
| 按主资料确定性分簇 | `graphLayout.ts` 的 `buildGraphLayout` | 保留；不为新视觉另写 force layout |
| 主资料回退规则 | `primaryDocumentByConcept` | 保留 mention 边优先、occurrence 回退 |
| 节点预算与展开 | `knowledgeGraphApi.ts` 的核心 48/120、展开 100/300 | 新全景默认请求展开预算，保留核心回退和截断提示 |
| 搜索与相邻上下文 | `searchMatches`、`visibleGraph` | 保留并接到图模式和词典模式的统一选中状态 |
| 聚焦淡化而非删除节点 | `relatedNodeIds`、`canvasNodes`、`canvasEdges` | 保留，新增关系标签的显示规则 |
| 可收起的左右浮层 | `overviewVisible`、`detailsVisible` | 保留图模式；词典模式使用稳定三栏 |
| 节点字段、直接关系、学习状态 | `NodeDetails`、`learningUnitsForConcept` | 拆成词典详情与 Mapping，不丢功能 |
| 页码/章节定位与原文预览 | `SourceViewer`、`previewMutation`、`formatSourceLocator` | 作为证据面板和原文弹窗的唯一真实来源 |
| 围绕概念提问 | `conceptQuestion`、`conceptContext` | 保留四个去重锚点，不能改成无上下文通用提问 |
| 开始练习 | `onStartLearning` 的 `/learning` state | 保留，放入 Mapping 的练习落点 |
| admin 只读图谱 | `KnowledgeGraphViewer({ readOnly: true })` | 保持只读，不显示生成、练习或原文授权动作 |

### 1.2 后端现状：可以直接复用的数据

`services/api/src/study_agent/modules/knowledge_graph/service.py` 当前是确定性只读投影：

- 节点：`course / document / concept`。
- 边：`contains / mentions / co_occurs`。
- 概念字段：`frequency / document_count / occurrence_count / occurrences`。
- 证据字段：`document_id / document_name / revision_id / chunk_id / locator_kind / page_ordinal / section_path / chunk_ordinal / count / excerpt`。
- 边预算：给 `co_occurs` 保留 `edge_limit // 3` 的确定性份额，不能改回旧装配顺序。
- 课程隔离：用户查询通过 `CourseModel + UserModel + Principal` 限定；管理端有单独权限路径。
- 上限：`MAX_GRAPH_NODES=100`、`MAX_GRAPH_EDGES=300`、`MAX_SOURCE_CHUNKS=4000`、每概念最多 12 个来源位置。

现有 API：

- `GET /api/v1/courses/{course_id}/knowledge-graph`
- `GET /api/v1/admin/courses/{course_id}/knowledge-graph`
- `GET /api/v1/courses/{course_id}/knowledge-graph/sources/{revision_id}/{chunk_id}/preview`

现有 Pydantic 契约：`services/api/src/study_agent/api/schemas/knowledge_graph.py`。

### 1.3 当前不存在、不能假装已经存在的数据

原型中的下列字段没有现成后端来源：

- 精确的概念定义与别名；
- 适用范围；
- 学习前置；
- 常见问法；
- 使用约束；
- `上位 / 下位 / 前置 / 衡量 / 机制 / 对照` 等人工语义关系；
- 词典版本、生成状态、来源指纹、历史回滚。

因此必须分两阶段：Stage 1 显示真实摘录与明确的未补全状态；Stage 2 才生成并持久化这些字段。

### 1.4 可复用的生成与后台任务经验

不要重新发明以下机制：

- `services/api/src/study_agent/modules/notes/demo_runner.py`
  - `_json_provider()`：复用 `JsonCompletionProvider`。
  - `_model_sources()` 的思想：模型只看到稳定短句柄。
  - `_coerce_model_draft()` 的思想：无效 claim 丢弃并记录，合法 claim 才保存。
  - `_render_demo_note()` 的思想：模型不可用时保留来源派生内容。
- `services/api/src/study_agent/modules/semantic_map/jobs.py`
  - `SKIP LOCKED` 认领；
  - owner + lease_version + token hash 三重 fencing；
  - heartbeat、retry、stale、coalescing；
  - 发布前再次检查来源未变化。
- `services/api/src/study_agent/semantic_map_runner.py`
  - 单并发 CLI、`--run-once`、轮询、JSON 输出模式。

注意：这些文件是复用模式，不是让新模块直接调用笔记私有函数并复用其 `_Material` 类型。词典要有自己的输入与契约。

### 1.5 与旧计划的关系

- Plan 022 的“非目标”曾明确“不引入 LLM 关系抽取或本体层”。本计划经用户明确确认后，**只 supersede 这一条非目标**。
- Plan 022 的分簇、边预算、fitView 修复、展开预算和测试证据全部继续有效。
- Plan 022 已记录的移动端标签约 4.2px、首个簇被面板遮挡、按簇展开未完成，是本计划要解决的遗留项。
- Plan 017–021 是语义地图链路，`features/semantic-map` 与 `modules/semantic_map` 不在本计划改造范围内。
- Plan 014 的 JPG 处置和旧组合门禁是独立遗留，不在本计划中顺手处理。

---

## 2. 不可破坏的约束

每一个实施切片开始前和结束前都检查以下约束。

### 2.1 工作区安全

- 先跑 `git status --short` 和针对目标文件的 `git diff -- <file>`。
- 当前 worktree 有大量 theme、KG、semantic-map 未提交工作，禁止 `git reset --hard`、`git checkout -- .` 或用全文件覆盖抹掉它们。
- 不把 theme、semantic-map、知识词典混成一个提交。
- 不修改无关节文件，不做全仓库 formatter。
- 不删除根目录未知 JPG 或用户资料。

### 2.2 RAG 与隐私

- 不修改 Dense、BM25、RRF、rerank、EvidenceGate、citation 的检索、排序、阈值和输出。
- 词典概念、关系和生成状态不得进入 RAG 排名或 EvidenceGate。
- 不向 Atlas、Nomic、额外外部 embedding 或新的外部 LLM 上传私有课程文本、图片、embedding、object key。
- 模型只使用当前项目已有的 `JsonCompletionProvider` 与已配置 chat provider，不新增供应商。
- 日志不记录完整课件、完整 prompt、完整模型响应或用户隐私。

### 2.3 数据与成本

- 不对 `study_agent` / `study_agent_eval` 使用破坏性 fixture 或 `TRUNCATE ... CASCADE`。
- 集成测试只用独立 `study_agent_test`。
- 不为了“让词典有数据”重跑 Index Runner。
- 不为词典读取 embedding 或向量行。
- 页面打开时不得自动调用付费模型。
- 文档变更时先标记词典 stale，不自动发起付费重建；必须由用户明确触发。
- 一个概念一次模型调用，失败按概念隔离，不能整批失败。
- 每个概念最多一次结构修复重试，必须计入用量与任务日志。

### 2.4 视觉与技术栈

- 不引入 Cytoscape、dagre、d3-force、ELK、Neo4j 或第二套图渲染体系。
- 继续用现有 `@xyflow/react`、CSS tokens、SourceViewer 和 React Query。
- 不把原型中的 OKLCH/十六进制色值直接复制到功能 CSS；映射到 `apps/web/src/styles/tokens.css` 的语义 token。
- 不覆盖 light/dark/高对比主题。
- 不通过缩小字体解决密度；可读性优先。

---

## 3. 目标产品结构与状态模型

### 3.1 两种同级视图，而不是两个独立页面

在 `/graph` 内增加 `viewMode: 'graph' | 'dictionary'`。

| 区域 | 全景图谱模式（默认） | 词典条目模式 |
|---|---|---|
| 左 | 不显示长期概念列表；控制面板可收起 | 概念索引、搜索、类型筛选 |
| 中 | 全课程分簇图谱 | 当前概念的完整结构化条目 |
| 右 | 当前概念摘要、直接关系、证据 | 当前概念的证据与原文定位 |
| 顶部 | `全景图谱 / 词典条目` 切换、搜索、适配视图、关系标签 | 同一切换；展开/收起条目 section |
| 选中状态 | 当前节点、直接关系、当前证据 | 复用同一当前节点与证据，不重新选择 |

要求：

- 从图模式打开“完整词典条目”时保留当前节点。
- 返回图模式时保留节点、缩放/平移状态、搜索文本和证据选择。
- 切换课程时清空选择、证据、预览和词典任务状态，禁止串课。
- admin 只读模式可看图与词典，但没有生成、练习、QA 跳转和私有原文动作。

### 3.2 图模式的交互规则

1. 默认请求展开预算，让真实课程尽量显示完整概念，而不是先固定 top 35。
2. 节点按主资料分簇，簇标签、跨簇边和跨章节关系可见。
3. 未选择节点时全图不淡化。
4. 选中节点后：
   - 当前节点为 `is-selected`；
   - 直接邻居为 `is-related`；
   - 其余节点为 `is-dimmed`，但仍可点击；
   - 相连边为 `is-focused`，其余边为 `is-dimmed`；
   - 默认只显示当前节点向外发出的关系标签，避免所有入边标签挤在中央；
   - “全部关系标签”只在用户明确开启时显示。
5. 搜索命中后保留相邻上下文，Enter 选择排序第一的结果并居中。
6. 双击概念进入词典模式；单击只更新摘要和证据，不能强制跳页。
7. “居中”使用现有 `fitView({ nodes: [{ id }], padding: 0.6, maxZoom: 1.15 })`，不能放大到失控。
8. 节点和边类型继续使用真实 `contains / mentions / co_occurs`，Stage 2 的生成语义关系必须用不同视觉与文案标识，不能冒充统计边。

### 3.3 词典模式的五类对象

| 原型对象 | Stage 1 的真实来源 | Stage 2 的真实来源 |
|---|---|---|
| Term 概念 | 当前 graph node | graph node + active dictionary entry |
| Mapping 学习映射 | 主资料、 occurrences、LearningUnit、QA、练习 | 同 Stage 1；模型不重复生成这些映射 |
| Constraint 使用约束 | 无则显示“尚未补全”，不能虚构 | 通过校验的 constraint claims |
| Relation 关系 | contains / mentions / co_occurs 的真实描述 | 统计关系 + 独立的语义关系 claims |
| Evidence 证据 | occurrence 原句、页码、SourceViewer | 同 Stage 1 + dictionary claim evidence |

### 3.4 Stage 1 的诚实降级文案

- 定义区域标题显示“课件摘录”，不是“语义定义”。
- 没有补全定义时显示：“当前展示与概念相关的课件摘录，补全词典后可形成结构化定义。”
- 没有适用范围/学习前置/常见问法/使用约束时，各区域显示明确空状态，不使用模型文案补齐。
- “建议提问”可以复用 `conceptQuestion(label)`，但必须标为应用生成的提问入口，不冒充课件中的常见问法。
- 模型未配置或后台未启用时，Stage 1 所有功能仍可使用。

### 3.5 必须覆盖的界面状态

- 首次加载、核心图加载后展开加载、展开失败保留核心图；
- 无就绪资料、无达标概念、搜索无结果；
- 节点被截断、接口达到上限、来源位置被截断；
- 词典未生成、生成中、部分成功、失败、stale、历史版本；
- 原文加载、原文失败、原文不可用；
- admin 只读；
- 320 / 390 / 768 / 1024 / 1440 / 2560 宽度；
- 键盘、200% zoom、reduced motion、dark/high-contrast。

---

## 4. Stage 1：真实数据落地实施切片

> Stage 1 不新增数据库表，不新增模型调用，不修改 RAG，不改变现有知识图响应 schema。

### Slice 0：对齐工作区与建立基线

**目标**：防止覆盖 Plan 014/022 和 theme 工作。

**操作**：

1. 执行 `git status --short`。
2. 对第四节列出的共享文件逐个执行 `git diff -- <file>`。
3. 记录当前分支、HEAD、目标文件是否已有未提交修改。
4. 跑现有基线：
   - `env -u NODE_ENV npm run typecheck`
   - `env -u NODE_ENV npm run test -- --run`
   - `uv run pytest services/api/tests/integration/test_knowledge_graph.py -q`
   - `PLAYWRIGHT_PORT=5176 npm run test:e2e -- --project=chromium-desktop`
5. 记录既有失败，不把环境问题当成新功能缺陷。
6. 把本文批准版复制为 `plans/023-knowledge-graph-ontology-dictionary.md`，并在 `plans/README.md` 新增索引；不要改写旧计划的历史验收。

**完成门槛**：基线结果和共享 diff 有记录；未开始写功能代码；没有重置工作区。

---

### Slice 1：建立纯数据适配层，不先改 UI

**目标**：把 graph response 转成词典视图所需的数据，逻辑可单测。

**新增文件**：

- `apps/web/src/features/knowledge-graph/knowledgeDictionary.ts`
- `apps/web/src/features/knowledge-graph/knowledgeDictionary.test.ts`

**建议类型**：

```ts
type DictionaryEvidence = {
  key: string
  occurrence: KnowledgeGraphOccurrence
}

type DictionaryEntryModel = {
  concept: KnowledgeGraphNode
  primaryDocument?: KnowledgeGraphNode
  sourceExcerpt?: DictionaryEvidence
  evidences: DictionaryEvidence[]
  relationships: GraphRelationship[]
  learningUnits: LearningUnit[]
  enrichment: null
}
```

**实现函数**：

- `buildDictionaryEntry(...)`：组合节点、主资料、真实关系、学习单元和证据。
- `selectPrimaryEvidence(node)`：沿用现有 occurrence 排序，不另造“最重要页码”。
- `evidenceKey(occurrence)`：使用 `document_id + revision_id + chunk_id`，与现有 `graphSourceKey` 对齐。
- `buildLearningMappings(...)`：复用 `learningUnitsForConcept` 的精确标签优先和来源匹配。
- `groupRelationships(...)`：按 contains / mentions / co_occurs 分组，不推断新语义。

**测试**：

- 主资料 mention 优先，occurrence 回退；
- 同 chunk 证据去重；
- 无 occurrence 时返回空状态而非异常；
- 保留 section/page locator；
- 学习单元匹配规则与现有实现一致；
- 不包含任何生成字段的虚假默认值。

**完成门槛**：纯函数测试通过，UI 尚未改变。

---

### Slice 2：拆分页面组件，先保持行为等价

**目标**：降低 1164 行 `KnowledgeGraphPage.tsx` 的修改风险，先移动结构，再做新交互。

**新增文件**：

- `apps/web/src/features/knowledge-graph/KnowledgeGraphWorkspace.tsx`
- `apps/web/src/features/knowledge-graph/GraphCanvas.tsx`
- `apps/web/src/features/knowledge-graph/KnowledgeDictionaryPanel.tsx`
- `apps/web/src/features/knowledge-graph/KnowledgeDictionaryEntry.tsx`

**保留/修改文件**：

- `KnowledgeGraphPage.tsx`：只负责课程查询、展开状态、顶层加载/错误/空状态和 admin 入口。
- `graphLayout.ts`：本切片不改。
- `KnowledgeGraphPage.test.tsx`：继续复用当前 `flowMocks`，移动 mock 的 import 路径，不断言内部文件结构。

**拆分要求**：

- `KnowledgeGraphWorkspace` 持有共享选择状态与视图状态。
- `GraphCanvas` 接收现有 nodes/edges 和 `onApiReady`，完整保留：
  - 节点坐标对账；
  - `nodeSignature` 变化后的重新 fit；
  - `initialWidth/initialHeight`；
  - 拖动位置保留；
  - `fitView` 参数。
- `KnowledgeDictionaryPanel` 先包装现有 `NodeDetails` 与 evidence 区域。
- `KnowledgeDictionaryEntry` 先渲染 Slice 1 的真实数据模型。
- 保持 `KnowledgeGraphViewer` 的导出签名和 `readOnly` 行为。

**回归测试**：当前 `KnowledgeGraphPage.test.tsx` 的全部用例必须先通过，再新增视图测试。

**完成门槛**：这是纯结构切片，截图无显著变化；没有顺手改布局参数。

---

### Slice 3：实现全景/词典双视图与统一选择状态

**目标**：落地用户已确认的主要交互。

**实现**：

1. `viewMode` 默认 `graph`。
2. 图模式隐藏长期左侧列表，显示全幅 React Flow 和右侧摘要。
3. 词典模式显示左索引、中央完整条目、右证据。
4. 增加“打开完整词典条目”和“返回全景图谱”。
5. 双击概念进入词典模式，单击只选中。
6. 视图切换保留：
   - `selectedNodeId`；
   - `selectedEvidenceKey`；
   - `searchQuery`；
   - `focusMode`；
   - React Flow 节点位置与 viewport。
7. 课程变化时重置所有局部状态并取消不再适用的请求。
8. 新全景默认 `expanded=true`；核心数据可先显示，展开请求期间使用 `keepPreviousData`。
9. 展开失败时显示可重试提示，保留核心图，不能清空画布。
10. admin 请求继续沿用现有核心预算，不改变后端管理端契约。

**测试**：

- 默认全景请求 expanded；
- 双击与按钮进入词典；
- 来回切换选择和证据不丢；
- 课程切换不串数据；
- 展开失败仍显示核心图；
- admin 不显示补全和授权动作。

**完成门槛**：两种视图均使用真实 graph response，无演示词条。

---

### Slice 4：完成词典字段区、Mapping、关系与证据联动

**目标**：实现原型的信息密度，但只显示真实内容。

**中央条目**：

- 概念名称、稳定 ID、频次、资料数、片段数、主资料；
- 课件摘录；
- Mapping：资料、笔记/学习单元、练习、QA；
- Constraint 空状态；
- 关系统计描述；
- Evidence 列表。

**右证据面板**：

- 当前证据页签；
- 资料名、页码/章节、chunk ordinal；
- occurrence excerpt；
- “查看原文”继续调用 `studyApi.getKnowledgeGraphSourcePreview`；
- SourceViewer 继续负责完整 PDF/Markdown 预览；
- 预览失败显示在当前证据旁，不能变成全局无上下文报错。

**关系标签**：

- 默认仅显示选中节点向外的边标签；
- 所有入边仍可高亮，但不同时显示文字；
- 全部标签开关有明确 pressed 状态；
- 不在边上重复打印权重，权重留在详情中。

**动作**：

- “问这个概念”沿用 `conceptQuestion` + 最多四个唯一锚点；
- “开始练习”沿用 `/learning` state；
- “存入笔记”若当前没有真实写路径，不在 Stage 1 伪造成功；使用现有学习/笔记入口，或明确标为后续动作，不能做一个只改按钮文字的假功能。

**测试**：

- 选中节点 → 证据更新；
- 选中证据 → SourceViewer 使用对应 revision/chunk；
- 选中关系邻居 → 节点与证据同步；
- Markdown section 定位保持既有行为；
- 预览失败定位正确；
- QA/练习 state 与现有断言一致。

**完成门槛**：界面所有内容都可追溯到 graph response、LearningUnit 或 SourcePreview。

---

### Slice 5：移动端、可访问性与主题

**目标**：解决 Plan 022 遗留的移动端 4.2px 标签问题，不把桌面全图机械缩小。

**桌面策略**：

- 保留全幅画布 + 可收起浮层。
- 首个簇不得默认被左浮层遮挡；通过初始 padding/选中簇居中解决，而不是再缩图。

**移动策略（≤860px）**：

- 默认以当前概念或其主资料簇为中心，不执行全课程最小缩放 fit。
- 设置可读的最小有效缩放，让节点文字的实际渲染尺寸不低于 10px。
- 所有节点仍存在于同一 React Flow，通过平移和双指缩放访问，不删除功能。
- 提供“适配当前”与“查看全图”两个明确动作；全图导致过小时给出提示，不偷偷改布局。
- 词典模式变为索引横滑、中央条目、证据面板的纵向顺序。
- 触控目标至少 44px；输入框至少 16px；不依赖 hover。

**可访问性**：

- 视图切换用按钮及 `aria-pressed`，或完整实现 tabs 键盘模型，二选一，不做半成品 tab role。
- 节点、关系、证据均可键盘到达；焦点样式清楚。
- 关系标签和状态不只靠颜色，保留文字/形状。
- `prefers-reduced-motion` 下取消 240ms 画布动画。
- 320px 与 200% zoom 不出现整页横向滚动；画布自身可平移。

**主题**：

- 先查看 `tokens.css` 当前 diff。
- 新样式使用 `--surface/--surface-subtle/--surface-muted/--text/--text-muted/--accent/--border` 和 graph tokens。
- 若需 dictionary 专用 token，只在 tokens 中增加语义角色，不在组件中写新色值。

**完成门槛**：实测移动标签可读；桌面/移动没有控件遮挡；dark 与 high-contrast 中关系层级仍可辨认。

---

### Slice 6：Stage 1 验收与文档同步

**需要更新的测试**：

- `KnowledgeGraphPage.test.tsx`
- `knowledgeDictionary.test.ts`
- `graphLayout.test.ts`（仅当布局实际变化）
- `knowledgeGraphApi.test.ts`
- `tests/e2e/mockApi.ts`
- `tests/e2e/kg-final-check.spec.ts`
- `tests/e2e/kg-real-check.spec.ts`
- `tests/e2e/knowledge-graph-visual.spec.ts`
- `tests/e2e/auth-graph.spec.ts`
- `tests/e2e/visualChecks.ts`（仅当共享 helper 确有需要）

**新增 E2E 场景**：

1. 默认完整全景 → 选中概念 → 关系高亮 → 证据同步。
2. 双击节点 → 完整词典 → 返回图谱 → 选择和 viewport 保留。
3. 搜索无结果、清空恢复。
4. 展开请求失败保留核心图。
5. 证据打开原文成功与失败。
6. 390px 当前节点居中、平移、词典切换、44px 触控。
7. dark/high-contrast 截图。
8. 节点/簇头无压叠，章节标题不被节点遮挡，图例不遮节点。
9. admin readOnly 不出现补全按钮。

**变异探针**：

- 临时移除“跟随新布局坐标”逻辑，节点压叠断言必须失败。
- 临时恢复旧的全部入边标签显示，中央标签重叠断言必须失败。
- 临时恢复移动端全图最小缩放，最小字号断言必须失败。
- 临时移除证据 key 中的 revision_id，跨 revision 证据串线测试必须失败。

**Stage 1 真实数据验收**：

- 使用当前真实 `study_agent`，只读调用现有 graph API。
- 记录实际文档、概念、边、chunk、truncated，不强迫它等于历史 12/69 或原型 35/64。
- 验证每个显示概念都能返回至少一个真实 occurrence，或明确显示无证据状态。
- 记录核心/展开响应 p50/p95、payload 大小；与 Slice 0 基线比较，p95 不超过基线 20%。
- 记录桌面和移动截图、控制台错误、页面错误。

**文档**：

- 更新 `plans/023...` 的 Stage 1 状态和实测证据。
- 更新 `plans/README.md`。
- 更新 [Codex 交接文档](../docs/dual-machine-handoff.md) 的当前状态与剩余 Stage 2。
- 临时调试 spec 必须删除或明确转为正式回归，不留无用途文件。

**Stage 1 完成后才允许进入 Stage 2。**

---

## 5. Stage 2：版本化词典补全实施切片

> Stage 2 的目标不是“让模型写更多字”，而是让每一条结构化内容都有证据、版本、失效语义和可恢复任务。

### Slice 7：新增词典持久化模型与迁移

**新增文件**：

- `services/api/src/study_agent/infrastructure/db/models/knowledge_dictionary.py`
- `services/api/alembic/versions/20261113_0029_knowledge_dictionary.py`
- `services/api/tests/integration/test_knowledge_dictionary_schema.py`

**修改**：

- `services/api/src/study_agent/infrastructure/db/models/__init__.py`

#### 5.1 `knowledge_dictionary_entries`

每个概念独立版本化，避免为了补全一个概念复制整门课程。

关键字段：

| 字段 | 说明 |
|---|---|
| `id` | UUID |
| `user_id / course_id` | 与课程相同的作用域，复合 FK 到 courses |
| `concept_key` | 直接复用现有 `concept:<sha256(label)>`，不改图谱 ID |
| `version` | 从 1 递增，按 course + concept 唯一 |
| `status` | `building / active / superseded / stale / failed` |
| `source_fingerprint` | 当前 active revisions + chunk hashes + tokenizer/prompt 版本的确定性 hash |
| `prompt_version` | 例如 `knowledge-dictionary-v1` |
| `provider_alias / provider_model` | 实际生成模型，不硬编码 |
| `usage` | JSONB，保存 token 用量，不保存完整响应 |
| `failure_code / failure_summary` | 安全的失败信息 |
| `created_at / updated_at / activated_at` | 生命周期时间 |

约束：

- `UniqueConstraint(course_id, concept_key, version)`。
- 每个 `(course_id, concept_key)` 最多一个 active，使用 PostgreSQL partial unique index。
- 新版构建不修改旧版；成功时同事务 supersede 旧版并 activate 新版。
- 失败时旧 active 不变。

#### 5.2 `knowledge_dictionary_claims`

所有生成内容统一成 claim，避免无证据的 JSONB 大段文本。

字段：

- `id / entry_id / user_id / course_id`
- `kind`：`alias / definition / scope / prerequisite / common_question / constraint / relation`
- `text`
- `constraint_kind`：可空，`applicability / calculation / misconception / boundary`
- `relation_type`：可空，`broader / narrower / prerequisite / measure / mechanism / contrast / related`
- `target_concept_key`：relation 必填，其他类型为空
- `ordinal`

约束：

- relation 的目标必须来自本次图谱候选概念集合，服务端验证，不能相信模型自由创造。
- `relation_type` 只能取受控值。
- definition 每个 entry 至多一条；其他字段按 ordinal 稳定排序。

#### 5.3 `knowledge_dictionary_claim_evidence`

字段：

- `claim_id / document_id / revision_id / chunk_id`
- `document_name`
- `locator_kind / page_ordinal / section_path / chunk_ordinal`
- `quote`
- `content_sha256`
- `ordinal`

约束：

- 复合 FK 对齐 document revision 与 chunk。
- 每条可发布 claim 至少一条有效证据。
- 保存 quote 是生成时快照；预览仍按 revision/chunk 授权读取，不能只凭文本信任。
- 删除课程时级联删除；旧 revision 不随新激活自动物理删除。

#### 5.4 `knowledge_dictionary_jobs`

复用 semantic map 的任务语义，但任务内容是概念补全：

- `user_id / course_id`
- `requested_concept_keys` JSONB，空数组表示当前图谱候选全集，API 层限制最大数量
- `requested_source_fingerprint`
- `status`：`pending / running / retry_wait / partial_success / succeeded / stale / failed / cancelled`
- `completed_concept_keys / failed_concepts` JSONB，用于逐概念恢复
- `attempt_count / max_attempts / available_at`
- `lease_owner_id / lease_token_hash / lease_version / lease_expires_at / heartbeat_at`
- `failure_code`
- `created_at / updated_at / completed_at`

约束：

- 每门课程最多一个 pending/running/retry_wait 任务，限制成本与并发。
- lease 非 running 时 owner/token/expires 必须为空，running 时三者必须齐全。
- 完成概念写入 checkpoint，进程重启不重新调用已成功概念。

**迁移验证**：

- upgrade/downgrade/再 upgrade；
- active 唯一约束；
- lease shape；
- 跨课程 FK 与 cascade；
- 不用真实业务库测试。

---

### Slice 8：实现证据包、prompt 与服务端校验

**新增文件**：

- `services/api/src/study_agent/modules/knowledge_dictionary/__init__.py`
- `services/api/src/study_agent/modules/knowledge_dictionary/evidence.py`
- `services/api/src/study_agent/modules/knowledge_dictionary/generation.py`
- `services/api/tests/unit/knowledge_dictionary/test_generation.py`

#### 5.5 证据包规则

- 候选概念只能来自当前 `KnowledgeGraphService` 的确定性投影，不能由模型新增节点。
- 每概念默认最多 6 个 chunk，单 chunk 有字符上限，总输入建议不超过 8,000 字符；写成 settings，不散落魔法数。
- 选择顺序沿用频次、主资料、页码、chunk ordinal，确定性一致。
- prompt 中显示 `S1...Sn`、资料名、页码、章节和文本。
- `source_fingerprint` 包含 active revision IDs、chunk hashes、tokenizer version 和 prompt version。
- 不读取向量，不调用 embedding。

#### 5.6 模型输出契约

模型只返回短句柄，不返回页码、citation ID 或资料路径：

```json
{
  "aliases": [{"text": "指令流水线", "sources": ["S1"]}],
  "definition": {"text": "……", "sources": ["S1", "S2"]},
  "scope": {"text": "……", "sources": ["S2"]},
  "prerequisites": [{"text": "……", "sources": ["S1"]}],
  "common_questions": [{"text": "……", "sources": ["S3"]}],
  "constraints": [{"kind": "calculation", "text": "……", "sources": ["S3"]}],
  "relations": [{"target_concept_key": "concept:<existing>", "relation_type": "measure", "text": "……", "sources": ["S2"]}]
}
```

#### 5.7 服务端校验规则

- 非对象、非数组合法结构进入一次修复重试；第二次仍失败则概念失败。
- 未定义 source handle、空文本、未知 target、非法 relation_type 的 claim 丢弃并计数。
- definition 必须存在且至少一条有效证据，否则概念不能 active。
- 其他 claim 可部分接受，但丢弃原因写入任务结果。
- 不允许模型生成的新 concept key 进入数据库。
- 证据必须在 prompt 冻结集合中，且与 course/user 匹配。
- 对 relation 额外要求：目标概念存在；证据支持该关系，不能把“共同出现”自动翻译成上位/下位。
- 保存前重新检查 source fingerprint；变化则标记 stale，不发布。
- 不通过降低引用校验来提高成功率。

**必测负例**：

- 空响应、Markdown 围栏、reasoning-only；
- 错句柄、缺句柄、重复句柄；
- 定义无证据但其他字段有证据；
- 目标不存在、relation_type 不存在；
- 资料中途换 revision；
- 仅部分 claim 合法；
- 模型返回超过字段/文本上限。

---

### Slice 9：实现逐概念后台任务、恢复与成本限制

**新增文件**：

- `services/api/src/study_agent/modules/knowledge_dictionary/jobs.py`
- `services/api/src/study_agent/modules/knowledge_dictionary/service.py`
- `services/api/src/study_agent/knowledge_dictionary_runner.py`
- `services/api/tests/unit/knowledge_dictionary/test_jobs.py`
- `services/api/tests/integration/test_knowledge_dictionary_jobs.py`

**修改**：

- `services/api/src/study_agent/config.py`
- `services/api/pyproject.toml`
- `services/api/src/study_agent/main.py`

**实现**：

1. `KnowledgeDictionaryJobRepository` 复用 semantic map 的 claim/heartbeat/fence/retry/coalesce 模式。
2. `KnowledgeDictionaryJobRunner.run_once()` 每次只处理一门课程任务，并逐概念执行。
3. 每个概念成功立即在独立事务中保存 checkpoint 和 active entry。
4. 单概念失败不阻断其他概念；任务最终可为 `partial_success`。
5. 已成功的 concept 不重复调用模型。
6. 发布前检查 fingerprint；源变化标 stale，旧 active 保持。
7. 新任务与旧任务合并，不能对同一课程并发生成。
8. 默认单并发，适配 2-core/2GB，不做多 worker 扩展。

**新增 settings**：

- `knowledge_dictionary_generation_enabled=False`
- `knowledge_dictionary_runner_enabled=False`
- `knowledge_dictionary_runner_poll_seconds=2.0`
- `knowledge_dictionary_runner_lease_seconds=300`
- `knowledge_dictionary_build_max_attempts=3`
- `knowledge_dictionary_build_retry_seconds=30`
- `knowledge_dictionary_max_concepts_per_job=100`
- `knowledge_dictionary_max_evidence_chunks=6`
- `knowledge_dictionary_max_evidence_chars=8000`
- `knowledge_dictionary_requests_per_minute=6`

**运行方式**：

- 新 CLI：`study-agent-knowledge-dictionary-runner --run-once`，轮询与 `--json` 仿照 semantic map。
- API lifespan 仅在 runner flag 开启时启动单循环，默认关闭。
- POST 任务响应包含 `runner_enabled`，前端能提示“任务已排队，但后台处理器未启用”，禁止无声永久等待。
- 新 POST route 纳入 expensive request rate limit，不能绕过现有限流。

**任务测试**：

- 两个 worker 只有一个 claim；
- heartbeat 过期可恢复；
- 错误 owner/version/token 不能完成发布；
- 重试、最大次数、coalescing；
- 第三个概念失败后重启，前两个不重新调用；
- 源变化后旧 active 仍可读且 stale；
- 无 provider 时不接受生成任务，Stage 1 不受影响。

---

### Slice 10：新增词典 API、契约和限流

**新增文件**：

- `services/api/src/study_agent/api/schemas/knowledge_dictionary.py`
- `services/api/src/study_agent/api/routers/knowledge_dictionary.py`
- `services/api/tests/integration/test_knowledge_dictionary_api.py`

**修改**：

- `services/api/src/study_agent/main.py`
- `packages/contracts/openapi/openapi.json`（只能生成）
- `apps/web/src/api/generated/schema.ts`（只能生成）
- `apps/web/src/api/types.ts`

**API 设计**：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/courses/{course_id}/knowledge-dictionary/entries/{concept_key}` | 读取 active entry；未生成返回稳定 404 code |
| GET | `/api/v1/courses/{course_id}/knowledge-dictionary/entries/{concept_key}/versions` | 读取版本摘要，不重复返回全部证据 |
| GET | `/api/v1/courses/{course_id}/knowledge-dictionary/entries/{concept_key}/versions/{version}` | 读取历史只读版本 |
| POST | `/api/v1/courses/{course_id}/knowledge-dictionary/jobs` | 明确触发全部或指定概念补全，返回 202 |
| GET | `/api/v1/courses/{course_id}/knowledge-dictionary/jobs/{job_id}` | 任务状态、完成数、失败数、runner_enabled |
| GET | `/api/v1/courses/{course_id}/knowledge-dictionary/jobs` | 当前课程最近任务 |

**响应要求**：

- entry 同时返回 `stale`、`source_fingerprint`、`version`、provider 摘要、claims、relations、evidence。
- 未生成时前端收到稳定的 `DICTIONARY_ENTRY_NOT_GENERATED`，并继续显示 Stage 1，不显示全页错误。
- 历史版本只读，不允许把旧版本一键激活；如需回滚，必须以旧版本为输入创建新版本并重新验证当前来源。
- 课程不可见统一 404，不能泄露课程存在性。
- admin 不自动获得用户课程生成权限；沿用现有 admin 只读边界。

**生成命令**：

```bash
npm run generate:api
```

生成后检查 diff，禁止手改 OpenAPI 或 generated TS。

---

### Slice 11：前端接入补全、版本和任务状态

**新增文件**：

- `apps/web/src/features/knowledge-graph/knowledgeDictionaryApi.ts`
- `apps/web/src/features/knowledge-graph/knowledgeDictionaryApi.test.ts`
- `apps/web/src/features/knowledge-graph/KnowledgeDictionaryBuildPanel.tsx`
- `apps/web/src/features/knowledge-graph/KnowledgeDictionaryBuildPanel.test.tsx`

**前端行为**：

1. 选中概念时读取 active entry；404 时保留 Stage 1 摘录。
2. 有 active entry 后显示定义、适用范围、学习前置、常见问法、约束、语义关系和版本。
3. 统计关系和生成语义关系分组展示，文案明确：
   - “统计关系：共同出现”；
   - “词典关系：由课件证据支持”。
4. stale 时保留旧内容并显示“来源已变化，需要重新补全”，不能伪装成当前版本。
5. “补全词典”只能由点击触发，显示本次概念数和模型调用上限。
6. 支持只补全当前概念，避免每次整课生成。
7. 任务面板显示 pending/running/partial_success/succeeded/failed、完成数、失败数、runner_enabled。
8. 页面卸载不取消后台任务；重新进入可恢复状态。
9. 版本下拉只读历史；不以“回滚”名义覆盖当前版本。
10. 失败时保留 Stage 1 或旧 active，不出现空白页。

**React Query**：

- 按 `courseId + conceptKey + version` 设置 query key。
- 任务运行时轮询 job，终态停止；离开页面停止轮询但不取消服务端任务。
- 成功后同时失效当前 entry、versions 和 graph 相关摘要，不触发 RAG 查询。

**权限与失败**：

- admin 不显示补全按钮。
- 未配置 provider、runner 未启用、429、404、500 都有可恢复文案。
- 不在 localStorage 存课件证据或模型响应。

---

### Slice 12：Stage 2 评估、真实验收与收尾

#### 5.8 后端测试矩阵

- schema/迁移/索引/级联；
- active 唯一与历史不可变；
- prompt 输入上限与确定性；
- source handle 映射与全部负例；
- definition 缺失、部分成功、全部失败；
- relation target/类型校验；
- source fingerprint 与 stale；
- 任务 claim/lease/retry/resume/coalescing；
- 跨 principal 读取和生成均拒绝；
- SQL  instrumentation 证明词典读取不访问 embedding/vector 行；
- RAG 非回归。

#### 5.9 前端测试矩阵

- 未生成回退、生成成功、stale、历史版本；
- 任务排队、运行、部分成功、失败、runner 未启用；
- 只补全当前概念，未自动整课生成；
- 关系类型分组正确；
- 证据弹窗与旧版本一致；
- dark/mobile/键盘路径。

#### 5.10 小样本真实评估

不要第一次就跑整门课。使用 6 个有代表性的真实概念：

- 一个基础定义型概念；
- 一个下位/对照概念；
- 一个数据相关类概念；
- 一个机制类概念；
- 一个性能指标类概念；
- 一个路径/网络类概念。

验收：

- 服务端发布 claim 的证据覆盖率必须为 100%。
- 未识别 source handle 和未知目标进入数据库的数量必须为 0。
- 至少 5/6 概念得到可发布定义；若便宜模型达不到，先改 prompt/证据，不放松 gate。
- 人工逐条核对定义、约束和语义关系是否被原句支持。
- 记录每个概念的输入/输出 token、重试次数、失败原因、provider usage；无法从 provider 获得价格时只记录 token，不编造成本数字。
- 小样本通过后再扩到 20 个，最后才允许全课程。

#### 5.11 最终门禁

```bash
env -u NODE_ENV npm run typecheck
env -u NODE_ENV npm run lint
env -u NODE_ENV npm run test -- --run
env -u NODE_ENV npm run build

uv run ruff check .
uv run ruff format --check .
uv run mypy -p study_agent
uv run pytest services/api/tests/unit -q
TEST_DATABASE_URL=postgresql+asyncpg://study_agent@127.0.0.1:54329/study_agent_test \
  uv run pytest services/api/tests/integration -q
uv run pytest services/api/tests/integration/test_queries.py services/api/tests/unit/answering -q

npm run generate:api
PLAYWRIGHT_PORT=5176 npm run test:e2e
```

补充要求：

- `NODE_ENV` 不干净时先处理环境，不修仓库来掩盖 `$RefreshReg$` 或 `React.act` 问题。
- E2E 默认不复用旧 dev server；只有明确需要时才设 `PLAYWRIGHT_REUSE_SERVER=1`。
- WebKit 不可用时明确写 `not covered`，不能把 Chromium 模拟当真实移动设备性能证据。
- 服务在验收后按用户偏好关闭，不长期占用本机资源。

---

## 6. 文件变更总清单

### 6.1 前端修改

- `apps/web/src/features/knowledge-graph/KnowledgeGraphPage.tsx`
- `apps/web/src/features/knowledge-graph/graphLayout.ts`（只有确有布局需要时）
- `apps/web/src/features/knowledge-graph/knowledgeGraphApi.ts`
- `apps/web/src/features/knowledge-graph/knowledge-graph.css`
- `apps/web/src/features/knowledge-graph/KnowledgeGraphPage.test.tsx`
- `apps/web/src/features/knowledge-graph/graphLayout.test.ts`（同上）
- `apps/web/src/features/knowledge-graph/knowledgeGraphApi.test.ts`
- `apps/web/src/api/types.ts`
- `apps/web/src/api/generated/schema.ts`（Stage 2 生成）
- `apps/web/src/styles/tokens.css`（只有新增语义 token 时，先看 diff）
- `tests/e2e/mockApi.ts`
- `tests/e2e/auth-graph.spec.ts`
- `tests/e2e/kg-final-check.spec.ts`
- `tests/e2e/kg-real-check.spec.ts`
- `tests/e2e/knowledge-graph-visual.spec.ts`
- `tests/e2e/visualChecks.ts`（仅共享需求）

### 6.2 前端新增

- `KnowledgeGraphWorkspace.tsx`
- `GraphCanvas.tsx`
- `KnowledgeDictionaryPanel.tsx`
- `KnowledgeDictionaryEntry.tsx`
- `KnowledgeDictionaryBuildPanel.tsx`
- `KnowledgeDictionaryBuildPanel.test.tsx`
- `knowledgeDictionary.ts`
- `knowledgeDictionary.test.ts`
- `knowledgeDictionaryApi.ts`
- `knowledgeDictionaryApi.test.ts`

均位于 `apps/web/src/features/knowledge-graph/`。

### 6.3 后端新增

- `services/api/src/study_agent/modules/knowledge_dictionary/__init__.py`
- `.../evidence.py`
- `.../generation.py`
- `.../service.py`
- `.../repository.py`（若 service/repository 职责分开）
- `.../jobs.py`
- `services/api/src/study_agent/infrastructure/db/models/knowledge_dictionary.py`
- `services/api/src/study_agent/api/schemas/knowledge_dictionary.py`
- `services/api/src/study_agent/api/routers/knowledge_dictionary.py`
- `services/api/src/study_agent/knowledge_dictionary_runner.py`
- `services/api/alembic/versions/20261113_0029_knowledge_dictionary.py`
- `services/api/tests/unit/knowledge_dictionary/test_generation.py`
- `services/api/tests/unit/knowledge_dictionary/test_jobs.py`
- `services/api/tests/integration/test_knowledge_dictionary_schema.py`
- `services/api/tests/integration/test_knowledge_dictionary_api.py`
- `services/api/tests/integration/test_knowledge_dictionary_jobs.py`

### 6.4 后端修改

- `services/api/src/study_agent/config.py`
- `services/api/src/study_agent/main.py`
- `services/api/src/study_agent/infrastructure/db/models/__init__.py`
- `services/api/pyproject.toml`
- `packages/contracts/openapi/openapi.json`（生成）
- `uv.lock` 不应变化，除非确实新增依赖；本计划默认不加依赖。

### 6.5 文档修改

- `plans/023-knowledge-graph-ontology-dictionary.md`
- `plans/README.md`
- `docs/dual-machine-handoff.md`

---

## 7. 后续执行者的停止条件

出现以下情况时，不要继续硬写：

1. 目标文件出现与本文假设不一致的大段未提交改动，无法确认归属。
2. 当前基线测试失败原因未记录，无法区分新旧问题。
3. 需要放松引用校验、权限校验或 RAG 非回归才能通过。
4. 需要把私有课程数据发送到新外部服务才能继续。
5. 需要真实业务库执行破坏性 fixture。
6. Stage 1 的真实数据闭环尚未通过，却准备开始模型生成。
7. Stage 2 小样本引用准确率不足，却准备整课生成。

停止后记录：当前切片、已改文件、失败命令、完整错误、与既有 diff 的冲突点、下一步最小动作。

---

## 8. 最终 Definition of Done

### Stage 1

- [x] 默认全景图展示真实课程的完整可用概念，且可回退核心视图。
- [x] 全景/词典双视图、搜索、聚焦、缩放、平移、证据和 QA/练习全部连通。
- [x] 所有字段来自真实 API；未补全字段没有伪造内容。
- [x] 移动端不再通过 4px 字号展示全图。
- [x] 主题、键盘、错误、空态、admin 只读均通过。
- [x] 真实数据、E2E、视觉、性能和 RAG 非回归证据齐全。

### Stage 2

- [x] 每个生成字段都由带证据的 claim 构成，没有无证据发布内容。
- [x] 概念逐版本保存，active 唯一，历史不可变，stale 明确。
- [x] 后台任务可恢复、可限流、可部分成功，失败不覆盖旧版本。
- [x] 页面打开不自动生成，支持单概念补全与任务状态恢复。
- [ ] 小样本与扩大样本的引用和人工质量评估通过。最新六组发布定义为 6/6，模型原稿为 5/6。59 条陈述附有 73 处有效引用，两条此前修订的关系通过复核。扩大样本尚待评估。
- [x] OpenAPI 与 generated TS 一致；新增/修改文件门禁通过，文档同步。全仓既有 2 个 learning-loop integration 失败与 23 个 formatter 文件已在 9.3 明示，并非本计划引入。

### 明确不在本计划内

- 不替换统计图谱为 Neo4j 或纯 LLM 图。
- 不做 EvoOntology 式版本 diff、离线单文件导出或 Schema/Tool 层浏览器。
- 不改语义地图 017–021 的 topic/LOD/overlay 路线。
- 不把词典关系用于学习掌握度或 RAG。
- 不自动进行付费全课程重建。
- 不处理 Plan 014 的 JPG、旧 formatter 或其他无关遗留。

---

## 9. 实施记录（2026-11-15）

### 9.1 Stage 1 已交付

- `KnowledgeGraphPage.tsx` 现在是查询与状态编排入口；`KnowledgeGraphWorkspace.tsx`、`GraphCanvas.tsx`、`KnowledgeDictionaryEntry.tsx`、`KnowledgeDictionaryPanel.tsx` 完成拆分。
- 全景图谱默认加载 expanded 预算；核心视图保留快速回退，展开失败保留核心图并显示重试。
- 全景/词典双视图共享选择、搜索、证据和 QA/练习 state；双击节点与“打开完整词典条目”均可进入词典。
- 默认只显示选中节点向外发出的关系标签；“显示全部关系标签”可显式打开全部标签。
- Stage 1 词典只展示真实课件摘录、学习映射、统计关系、页码证据；定义/范围/约束未生成时显示明确空状态，不伪造内容。
- 移动端以当前概念为中心，基础字号 11px，有效字号测试 ≥10.5px；增加“查看完整图谱”入口，不再把整课缩到 4px。
- 视图切换后回到词典标题并重置页面滚动；词典三栏在移动端按自身高度堆叠。
- admin 只读模式下不出现生成、QA、练习或私有原文动作。

### 9.2 Stage 2 已交付

- 迁移 `20261113_0029_knowledge_dictionary.py`：entries / claims / claim evidence / jobs 四张表，含 active 唯一、relation/constraint shape、lease shape 和复合作用域外键。
- `modules/knowledge_dictionary`：
  - evidence bundle 只读取授权 active chunks，含确定性 fingerprint；
  - prompt 只暴露 `S1..Sn` 与已有候选 concept key；
  - 服务端丢弃未知句柄、未知 relation target、非法 constraint/relation 类型；
  - definition 必须有来源才能发布；
  - 每个概念独立版本，成功后同事务 supersede 旧 active；
  - 读取时按 revision/hash 检测 stale。
- 后台任务支持单课程单一 active job、`SKIP LOCKED` claim、owner+lease+token fencing、逐概念 checkpoint、partial success、source changed stale。
- API：entry、versions、create job、latest job、job detail；generation 和 runner 默认关闭，页面打开不会触发生成。
- 前端补全入口、任务状态、runner 未启用提示、版本下拉、stale 提示和服务端 claim evidence 展示已接通。
- `study-agent-knowledge-dictionary-runner` CLI 已加入；API lifespan 可在开启 runner flag 后运行单循环。
- OpenAPI 与 generated TS 已重新生成。

### 9.3 自动化与真实数据证据

**前端**
- `env -u NODE_ENV npm run test -- --run` → **286 passed**
- typecheck / lint / build → 通过
- `chromium-desktop` 全量 E2E → **40 passed, 1 mobile-only skipped**
- `chromium-mobile` 全量 E2E → **41 passed**
- 修正了既有 NotesPage 模板数量断言（3 → 当前 5 种模板）。

**后端**
- 隔离本机真实 provider 环境变量后，`pytest services/api/tests/unit -q` → **391 passed**
- 新词典 integration：schema / API / service / jobs / runner，包括版本切换、stale、跨 principal、runner disabled、无 provider、fake provider 端到端、单写者 fencing → **7 passed**
- `mypy -p study_agent` → **169 source files, no issues**
- 所有新增/修改文件 Ruff check 通过。
- 全仓 integration：**202 passed, 2 failed**。两个失败均为既有 `test_learning_loop.py` 的 parsed evidence 列表为空，与知识图谱/词典/RAG 改动无关；未在本计划内改写该功能。
- 全仓 `ruff format --check .` 仍报告 23 个既有未格式化文件（含 Plan 022/其他 dirty work），未做全仓 formatter 以免改动用户未提交内容。新增/修改文件已单独格式化并通过检查。

**真实 `study_agent` 数据（2026-11-15，只读 graph API）**

| 指标 | Expanded | Core |
|---|---:|---:|
| 文档 | 14 | 14 |
| chunks | 469 | 469 |
| 概念 | 85 | 33 |
| 边 | 300 | 120 |
| contains / mentions / co_occurs | 14 / 186 / 100 | 14 / 66 / 40 |
| payload | 847,369 B | 329,406 B |
| p50 | 619.3 ms | 599.3 ms |
| p95 | 713.7 ms | 647.3 ms |
| truncated | true | true |

- 全新 API（8001）真实请求确认：未生成 entry → `404 KNOWLEDGE_DICTIONARY_ENTRY_NOT_GENERATED`；latest job → `null`；关闭 generation → `403 KNOWLEDGE_DICTIONARY_GENERATION_DISABLED`。
- 真实库已迁移到 `20261113_0029`。
- 注意：本机存在两个 PostgreSQL 入口。Alembic 默认配置使用 Unix socket 库，API 使用 `127.0.0.1:54329`。两者都已升级到 0029；后续应以 `DATABASE_URL` 调用 `upgrade_database()`，不能只看 Alembic 默认 URL。

### 9.4 尚未执行

- **真实付费模型 6 概念小样本未执行。** 当前运行配置 generation/runner 均关闭；自动化用 fake provider 验证了完整管线。要执行前必须显式设置：
  - `KNOWLEDGE_DICTIONARY_GENERATION_ENABLED=true`
  - `KNOWLEDGE_DICTIONARY_RUNNER_ENABLED=true`（或启动 CLI runner）
  - 确认使用便宜模型和调用预算，再对 6 个概念小样本运行。
- WebKit 二进制仍不可用，WebKit 未覆盖。
- 两个既有 learning-loop integration 失败和 23 个既有格式问题不是本计划交付的一部分。

### 9.5 六概念真实模型验收（2026-12-11）

- 本次以 `deepseek-flash` 对六类概念各调用一次，生成 6 个 v1 条目，0 次失败，0 次重试。供应商返回 20,032 个输入 token、3,534 个输出 token。
- 入库的 54 条陈述全部带引用，74 处引用均与当前课程原文定位匹配。18 条关系的目标均在候选名单内。
- 对照课件后，3 个定义可直接采用，1 个词条整体可采用。主要问题为用局部示例定义通用概念、混合不同语境，以及把截断词和章节指代用作概念关系目标。
- 先改进词头、证据选择与定义范围，再用同组复验。逐项判定、页码、用量及待确认事项见本地 `.local/plan023-sample/验收报告.md`。

### 9.6 完整术语、调度分义与同组复验（2026-12-11）

- 图谱与词典共享完整展示名和搜索别名。课件正文中的专业表达决定概念出现位置，章节指代排除在节点和生成关系目标之外。两个调度义项各自生成、各自引用，旧版本仍可按原键读取。
- 保持同一课程、模型和证据上限。原六组生成七个词条，两条调度定义都通过才计一组。逐页复核后可直接采用的定义为 5/6 组、6/7 条。
- 54 条陈述带有 69 处有效引用。9 条语义关系中有 2 条目标或类型与原文不符。未通过的一组将真相关的定义泛化到了包含名相关的整个概念。
- 真实模型调用 7 次，无失败或重试，输入 23,937 token，输出 3,370 token。每条定义、约束、关系及其页码和核查意见见本地 `.local/plan023-round2/复验报告.md`。

### 9.7 指令数据相关与两条指定关系复验（2026-12-11）

- 第 9 讲第 36 页给出完整分类时，生成器要求定义和引用覆盖写读、读写、写写三类。最终发布定义正确区分 RAW 的值传递和 WAR、WAW 的同名约束。
- 首批生成 6/7 条，互连网络的定义两次未通过格式或引用校验，模型也漏写了两条正确关系。补充重试反馈，并在当前证据明确写出倒数公式或调度对象时从原句提取关系。
- 同一课程使用 `deepseek-flash` 独立重跑完整六组。七条均一次生成。六组定义通过五组，两条调度义项均通过。流水线定义引用了设计原则，却漏讲任务分段与重叠执行。两批结果分别保留。
- 两条指定关系均已在发布词典和浏览器核对。CPI 与 IPC 的倒数关系见第 3 讲第 6 页，非线性流水线任务启动调度的作用对象见第 8 讲第 11 页。51 条陈述的 63 处引用均可定位。逐组判定和模型用量见本地 `.local/plan023-round3/复验报告.md`。

### 9.8 流水线的分段、重叠与同组复验（2026-12-11）

- 第 7 讲第 5 页说明任务分段并交给独立部件，第 6 讲第 6 页展示相邻两条指令同时执行与取指。词典可从当前课件修订版选入未重复词头的直接例子，仍遵守原证据上限。
- 初次全量任务更新 6/7 条，单项诊断也复现了流水线定义缺少跨任务重叠机制的问题。补入直接例子后，同一模型独立重跑全部六组七条，七条均一次发布。
- 最终模型原稿为 5/6。流水线按本次两处可定位的课件原文补足，其余六条定义保持模型原文。发布定义为 6/6，两条调度义项都通过。词典页面已逐条核对。
- 59 条陈述带有 73 处有效引用，CPI 与 IPC、非线性流水线任务启动调度与流水线的关系均保留。逐项判定、原稿和调用记录见本地 `.local/plan023-round4/复验报告.md`。
