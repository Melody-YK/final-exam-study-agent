# Plan 015 正式设计：考试感知的每日复习计划（exam-aware daily review plan）

> **文档性质**：`plans/015-exam-aware-review-plan.md` 的正式设计文档（spike 产出，Step 1–4 落地）。
> **状态**：待维护者评审；本阶段**不实现任何生产代码**，不新增/修改实体、迁移、OpenAPI、生成契约或 UI。
> **硬约束**：保持 mastery 0/1/3/7 语义与既有排除项不变（见 §1.2、§1.3）；服务端 UTC 时钟权威。
> **漂移检查**：`git diff --stat 04855af..HEAD -- docs/learning-loop.md apps/web/src/features/learning apps/web/src/api services/api/src/study_agent/modules/learning`（本设计基于该基线编写，仅引用事实、不改代码）。

## 覆盖核对清单

| 委托方要求 | 章节 |
|---|---|
| typed inputs（类型化输入） | §2.1 |
| date timezone（日期与时区） | §2.2 |
| scope（考试范围） | §2.1、§3.1、§3.4 |
| daily time（每日可用时间） | §2.1、§3.5 |
| question types（题型） | §2.1、§3.1 |
| defaults（默认行为） | §2.3 |
| validation（校验与错误码） | §2.4 |
| deterministic priority algorithm（确定性优先级算法） | §3.2–§3.7 |
| reason codes（原因码） | §3.4 |
| fixtures（fixture 场景） | §4 |
| API / UI / auth / deep links | §5 |
| evaluation metrics（评测指标） | §6.1–§6.2 |
| small consented user study（小型同意制用户研究） | §6.3 |
| preserve mastery 0/1/3/7 rules and exclusions | §1.2、§1.3 |

---

## 1. 目标、边界与不变式

### 1.1 目标

把既有掌握度事实（`mastery_level`、`next_review_at`、`source_status`、`practice_status`）转成一个**确定性、可解释、有界工作量**的每日动作列表：回答“今天该练什么、为什么、要多久”。产品承诺（`agent.md:14-17`）的输入是考试日期、考试范围、题型和可用时间；本设计把它们全部类型化并纳入调度，但不假装掌握度估计是完美的。

### 1.2 排除项（preserved exclusions）

本设计**不引入**（沿用 `plans/015` Scope 与 `docs/learning-loop.md` 不做事项）：

- 不引入 LLM 规划器；优先级必须是纯函数。
- 不替换 0/1/3/7 天复习间隔（不是新的 SRS）。
- 不后台无限生成题目；新单元练习仍走既有 `POST /practice-batches` 显式生成。
- 不新增题型（仅 `single_choice`、`true_false`、`short_answer`、`calculation`）。
- 不接入外部日历；blackout 只是本地日期集合。
- 不做教师端/班级/协作功能。
- 不做生产实现、迁移、OpenAPI/生成契约改动。
- 不从不可信模型输出猜测考试范围；范围只能由用户从既有学习单元 ID 显式选择。

### 1.3 必须保持的掌握度语义（mastery 0/1/3/7）

以下语义是**底层事实**，本设计只读消费、绝不修改（锚点：`docs/learning-loop.md:36-38`、`services/api/src/study_agent/modules/learning/mastery.py`、`scheduling.py`）：

| 规则 | 现值（保持不变） |
|---|---|
| 掌握等级 | `new(0)`、`learning(1)`、`review(2)`、`mastered(3)`（`MasteryLevel.value_number`） |
| 复习间隔 | `REVIEW_INTERVAL_DAYS = {new: 0, learning: 1, review: 3, mastered: 7}`（天） |
| 答对 | 等级 +1，上限 3；连续正确继续推进 |
| 答错 | 等级 −1，钳制在 0 |
| 查看提示后答对 | 最多 +1 |
| 错误或低掌握度 | 回到当天/次日（`next_review_at` = 0 或 1 天） |
| 时间 | 所有调度决策由服务端 UTC Clock 计算；`next_review_at` 必须 timezone-aware（契约 validator 强制） |
| 学习单元 | 课程级稳定实体，`canonical_key` 课程内唯一，`kind ∈ {section, concept}`，ID 不用图谱节点 ID |

**读写边界**：计划器只**读** `mastery_level`、`next_review_at`、`source_status`、`practice_status`、题型与证据统计；掌握度更新仍只由既有 attempt → `update_mastery` → `next_review_at` 路径写。计划器**永不写回**这些字段。

---

## 2. 用户输入、时区与校验

### 2.1 类型化输入表（typed inputs）

设置按 **（用户, 课程）** 归属（推荐方案，决策点见 §5.1），字段如下：

| 字段 | 类型 | 约束 | 默认 | 必填 |
|---|---|---|---|---|
| `exam_date` | `date`（ISO 8601 `YYYY-MM-DD`） | `local_today ≤ exam_date ≤ local_today + 366` | `null`（无考试日期 → no-exam 模式） | 否 |
| `timezone` | `string`（IANA tz id） | 必须可被 `ZoneInfo` 解析；`UTC` 恒合法 | `"UTC"` | 否 |
| `exam_scope_ids` | `list[LearningUnit.id]` | 1–50 个、去重、均属于本课程且 `status=available`；允许含暂不可练习单元（进入 excluded） | `[]` = 整课范围 | 否 |
| `daily_minutes` | `int` | `5 ≤ x ≤ 180`，且 `x % 5 == 0` | `30` | 否 |
| `target_question_types` | `list[QuestionType]` | 非空、去重、是 `{single_choice, true_false, short_answer, calculation}` 的子集 | 全部 4 种 | 否 |
| `blackout_days` | `list[date]` | 每项 `≥ local_today`、去重、≤ 31 项 | `[]` | 否 |

说明：

- 复用既有契约枚举：`QuestionType`（`packages/contracts/python/src/study_contracts/learning_loop.py:39`）、`LearningUnit.id`、`MasteryLevel`。
- 范围选择使用**既有学习单元 ID**（不是图谱节点 ID、不是章节路径），与练习 API 的 `learning_unit_ids` 同源同校验。
- 设置存储只保存 `timezone` 字符串（IANA 名），不持久化 UTC 偏移，避免 DST 漂移。

### 2.2 日期与时区语义（date / timezone）

- **调度权威**：所有 `next_review_at` 比较在 UTC 进行（`now_utc` 由服务端 clock 注入，tzinfo 必须非空，同 `scheduling.py` 的校验）。
- **本地日**：`local_today = now_utc.astimezone(ZoneInfo(timezone)).date()`。它只用于两个纯计算：`days_until_exam = (exam_date − local_today).days` 与“今天到期/逾期天数”的展示边界。
- **考试日期**：`exam_date` 是用户时区下的日历日；不换算成 UTC 时刻参与比较，仅经 `local_today` 差值得出剩余天数。这样 `(now_utc, timezone, exam_date)` 三元组完全决定 proximity，无歧义、无 DST 跳变。
- **时区缺省**：未设置时用 `UTC`（等于不做本地化展示）；设置后仅影响“本地日”与显示，不改变任何 UTC 决策。

### 2.3 缺失与矛盾输入的默认行为（defaults）

| 情形 | 行为 |
|---|---|
| 未设置 `exam_date` | no-exam 模式：proximity 因子关闭（`prox_c = 0`），仍按逾期/薄弱生成当日计划；响应 `warnings` 含 `no_exam_date` |
| 未设置 `exam_scope_ids` | 整课范围：所有可练习单元均为候选 |
| 范围含证据不足/失效单元 | 不报错；进入 `excluded`（`insufficient_evidence` / `stale_source`），并在 `warnings` 列出；若过滤后无候选 → 422 `scope_has_no_practiceable_units` |
| `target_question_types` 与单元无交集 | 单元不调度，进入 `unscheduled`（`type_mismatch`），用户可改题型后重取计划；不拒绝整份设置 |
| `blackout_days` 含今天 | 当日计划 `scheduled = []`，返回 200 + `warnings: ["blackout_day"]`，不报错 |
| 时间预算过小（任何候选 `est_minutes` 都放不下） | `scheduled = []`，全部候选进入 `unscheduled`（`insufficient_capacity`），`warnings: ["budget_undersized"]` |

### 2.4 校验与错误码（validation）

`PUT settings` 与 `GET daily` 的参数校验失败返回 `422`（problem detail 携带 `code`）：

| code | HTTP | 触发条件 |
|---|---|---|
| `invalid_timezone` | 422 | IANA tz 无法解析 |
| `exam_date_in_past` | 422 | `exam_date < local_today` |
| `exam_date_too_far` | 422 | `exam_date > local_today + 366` |
| `unknown_scope_unit` | 422 | scope 内某 ID 不属于该课程 |
| `scope_unit_not_available` | 422 | scope 内某 ID 存在但 `status != available` |
| `scope_has_no_practiceable_units` | 422 | 过滤后无任何候选（§2.3） |
| `daily_minutes_invalid` | 422 | 超出 5–180 或非 5 的倍数 |
| `unsupported_question_type` | 422 | target 含非枚举题型 |
| `blackout_days_invalid` | 422 | 含过去日期或超过 31 项 |
| `settings_conflict` | 409 | `If-Match` revision 不匹配（§5.4） |

`warnings`（200 级、信息性）：`no_exam_date`、`blackout_day`、`scope_partially_excluded`、`no_practiceable_candidates`、`budget_undersized`。

### 2.5 与计划 Step 1 的验证对照

- ✅ 类型化输入表（§2.1）、校验规则与错误码（§2.4）、默认行为（§2.3）齐备。
- ✅ 服务端 UTC 权威、`timezone` 只影响本地日与展示（§2.2）。
- ✅ 失效/证据不足单元禁止调度（§3.1 硬过滤 + §4 场景 F5/F6）。
- ✅ 本阶段不实现任何新实体/API（§5 仅为契约提案）。

---

## 3. 确定性优先级算法（deterministic priority）

### 3.1 候选集、排除与分类

输入为课程学习单元快照（每单元含 `status`、`sources[].status`、`practice_status`、`mastery_level`、`next_review_at`、`prototype_question_type`、有效题目列表）。分类如下（顺序即优先级）：

| 分类 | 条件 | 去向 |
|---|---|---|
| **候选（candidate）** | `status=available` ∧ 存在 `source_status=valid` ∧ `practice_status ∈ {ready, low_confidence}` ∧ 非旧占位单元 ∧ 题型可覆盖（见下） ∧（范围为空 ∨ 在范围内） | 进入评分与打包 |
| **unscheduled** | 可练习但（a）未到期且不薄弱，或（b）范围外，或（c）题型不匹配，或（d）预算耗尽 | 可见但今日不调度 |
| **excluded** | 来源失效 / 证据不足 / 旧投影占位 | 不可练习，禁止进入 scheduled |

题型可覆盖（type-eligible）：

- 单元已有有效题目：∃ 有效（`ready`、非 stale）题目 `question_type ∈ target_question_types`。
- 单元无题目（NEW，从未作答）：`prototype_question_type is None ∨ prototype_question_type ∈ target_question_types`（`knowledge_recall` 模式无原型时全部题型可用）。

与既有 `review_queue`（`service.py:1827`）一致地跳过 `_is_legacy_zero_placeholder` 旧投影占位单元。

### 3.2 纯函数契约

```python
# 设计契约（非实现）。输出只由三个输入决定，无随机、无墙钟自读、无 DB 顺序依赖。
def build_daily_plan(
    *,
    units: Sequence[LearningUnitSnapshot],   # 课程全部学习单元 + 掌握/来源事实
    settings: ReviewPlanSettings,            # §2.1
    now_utc: datetime,                       # 服务端 UTC clock；tzinfo 必须非空
) -> DailyReviewPlan:                        # §5.3 的响应形状
    ...
```

### 3.3 评分因子与公式

对每个候选单元：

```
level       = mastery_level.value_number                 # 0..3
weakness    = 3 − level                                  # 0..3（与 review_queue 的 weakness_score 同源）
overdue_days= max(0, floor(秒(now_utc − (next_review_at or now_utc)) / 86400))
in_scope    = (exam_scope_ids 为空) or (unit.id ∈ exam_scope_ids)
days_until  = (exam_date − local_today).days  # exam_date 为 null 时视为 None
prox_c      = 0.0 若 days_until is None 否则 max(0.0, 1.0 − days_until/14)   # 仅 14 天内生效
readiness   = 1.0 若 practice_status == ready 否则 0.5                          # low_confidence
est         = est_minutes(unit)                                                  # §3.5

due_c       = 0.5 + 0.5·min(overdue_days, 7)/7   若 overdue_days ≥ 1
due_c       = 0.0                                 否则
weak_c      = weakness / 3

score = 100·(0.55·due_c + 0.30·weak_c + 0.15·prox_c) + 5.0·readiness − 0.5·(est/5)
```

设计说明：

- **范围（scope）** 作为**资格门 + 原因码**参与优先级，而不是评分权重：设置范围后，范围外单元整体进入 `unscheduled`（`outside_scope`），因此“范围内的单元同等属于考试范围”，不需要在候选内部再叠加一个恒为 1 的权重；这保证 `scope_compliance` 是硬不变量（§6.1）。
- **逾期压制一切**（除考试临近外）：任何逾期单元 `due_c ≥ 0.5·0.55`，高于未逾期单元的整项 weak 分量上限 `0.30`，符合“逾期优先”的产品直觉。
- **考试临近**：范围内且 ≤ 7 天时主原因直接为 `exam_scope`（§3.4），并把 mastered 单元也纳入最终巩固。
- **证据就绪**只做小加分（`readiness ≤ 5`）；不充足单元已在 §3.1 被排除。
- **努力量**只影响打包与展示（§3.5），对排序只给微小惩罚，避免“简单题挤掉薄弱题”。

### 3.4 主原因优先级与 reason codes 表

主原因按固定优先级取第一个命中的（确定性）：

```
1. exam_scope       若 in_scope 且 days_until ≤ 7          # 考试最终巩固
2. overdue          若 overdue_days ≥ 1                     # 逾期 ≥ 1 天
3. due_today        若 next_review_at ≤ now_utc             # 今天到期（逾期 < 1 天）
4. weak_foundation  若 level ≤ learning（含 NEW 从未作答）
5. not_due          否则                                     # 未来复习且不薄弱
```

| code | 分类 | 含义 | 可否 scheduled |
|---|---|---|---|
| `exam_scope` | primary | 在考试范围内且距考试 ≤ 7 天（最终巩固） | 是 |
| `overdue` | primary | `next_review_at` 早于今天（逾期 ≥ 1 天） | 是 |
| `due_today` | primary | 今天到期（`next_review_at ≤ now`，逾期 < 1 天） | 是 |
| `weak_foundation` | primary | 薄弱基础：等级 ≤ learning，或 NEW 从未作答 | 是 |
| `not_due` | unscheduled | 未到期且不薄弱 | 否 |
| `outside_scope` | unscheduled | 设置了考试范围但该单元不在范围内 | 否 |
| `type_mismatch` | unscheduled | 无目标题型可用题目（或原型题型不在目标题型） | 否 |
| `insufficient_capacity` | unscheduled | 符合调度原因但今日分钟预算已耗尽 | 否 |
| `stale_source` | excluded | 来源失效 / 单元不可用，禁止调度 | 否 |
| `insufficient_evidence` | excluded | 证据不足（`practice_status` 非 ready/low_confidence） | 否 |
| `legacy_placeholder` | excluded | 旧投影占位单元（同 review_queue 跳过逻辑） | 否 |

`PlanItem.reason_codes` = `[主原因, ...次要]`，次要按固定顺序追加（确定性）：`scope`（在范围内）、`exam_scope`（≤ 14 天但未命中主原因）、`weak_foundation`（`weakness ≥ 2` 但未命中主原因）。

### 3.5 工作量约束与容量打包（daily time）

```
EST_MINUTES = {single_choice: 1, true_false: 1, short_answer: 3, calculation: 5}

representative_type(u) =
    u.prototype_question_type                      若设置且 type-eligible
    否则 min(有效题目中 target 题型，按 (question_type, question_id) 取最小)
    否则 None
est_minutes(u) = EST_MINUTES.get(representative_type(u), 2)   # 无信息时默认 2 分钟
```

打包：按排序后的候选顺序**贪心填充** `daily_minutes` 预算（§3.6 排序结果）；放得下 → `scheduled`；放不下（即使主原因可调度）→ `unscheduled` + `insufficient_capacity`。`planned_minutes = Σ est(scheduled)` 恒 `≤ daily_minutes`（硬约束）。

### 3.6 排序与 tie-breakers

候选按复合键排序（全部显式、无隐式 DB 序）：

```
key(u) = (−score(u), −overdue_days(u), mastery_level.value_number(u), u.id)
```

- 前三个键让分数、逾期天数、薄弱程度依次主导；
- 最后用 `learning_unit_id` 升序兜底：同分项顺序完全确定，与数据库返回顺序无关 → 稳定性（§6.2）。

### 3.7 确定性保证

1. 输出是 `(units, settings, now_utc)` 的纯函数；`now_utc` 在请求开始时快照一次。
2. 同一 `local_date` 内、同一 settings revision、同一 UTC 快照 → 逐字节相同（`sha256(响应体)` 相同，§6.2）。
3. 不读模型、不读随机源、不依赖行序（显式 tie-breaker）。
4. `warnings`/`reason_codes` 顺序固定（表序/固定追加序）。

### 3.8 与计划 Step 2 的验证对照

- ✅ 纯函数覆盖 due、mastery、overdue age、scope、evidence readiness、estimated effort、exam proximity 全部七因子（§3.3）。
- ✅ tie-breakers 与可解释原因码（§3.4、§3.6）。
- ✅ 预算有界、未调度项可见（§3.5）。
- ✅ fixture 场景覆盖无考试日期、远考试、临近考试、零时间、失效来源、薄弱前置、并列（§4.2），输出确定性可解释（§3.7）。

---

## 4. Fixtures（fixture 场景）

### 4.1 fixture 数据（脱敏）

沿用 `docs/learning-loop.md:42-48` 的公开合成数据（不自制私有课程材料）：章节 `函数基础`（概念 `函数定义`、`定义域`）、章节 `矩阵基础`（概念 `矩阵加法`），各绑定一个活动 Revision chunk；六道题混合选择题与判断题。另加合成边界单元（同属脱敏命名）：

| learning_unit_id | label | kind | level | next_review_at | practice_status | source | 代表题型 |
|---|---|---|---|---|---|---|---|
| `lu_fn_definition` | 函数定义 | concept | learning | now −1d | ready | valid | single_choice |
| `lu_fn_domain` | 定义域 | concept | new（从未作答） | null | ready | valid | true_false |
| `lu_matrix_add` | 矩阵加法 | concept | mastered | now +2d | ready | valid | single_choice |
| `lu_calc_a/b/c` | 计算题原型 1/2/3 | concept | learning | now −1d | ready | valid | calculation |
| `lu_fn_legacy` | 旧章节占位 | section | new | null | ready | valid | —（旧占位） |
| `lu_stale_x` | 失效单元 | concept | review | now −3d | ready | **stale** | — |
| `lu_weak_evidence` | 弱证据单元 | concept | learning | now −1d | **insufficient_evidence** | valid | — |

### 4.2 场景矩阵（期望输出确定性）

固定前提：`now_utc = 2026-08-19T02:00:00Z`、`timezone = Asia/Shanghai`（`local_today = 2026-08-19`）、`daily_minutes = 30`（F4 除外）。

| # | 场景 | 输入要点 | 期望输出（scheduled 顺序 + 主原因；unscheduled/excluded 要点） |
|---|---|---|---|
| F1 | 无考试日期 | `exam_date=null`、scope=[] | `[lu_fn_definition(overdue), lu_fn_domain(weak_foundation)]`；`unscheduled=[lu_matrix_add(not_due)]`；`excluded=[lu_fn_legacy(legacy_placeholder), lu_stale_x(stale_source), lu_weak_evidence(insufficient_evidence)]`；`warnings=[no_exam_date]`；无 `exam_scope` 码 |
| F2 | 远考试 | `exam_date=+30d`、scope=[] | 同 F1 顺序（`prox_c=0`，30 天不触发临近）；`warnings=[]` |
| F3 | 临近考试 | `exam_date=+3d`、scope=`[lu_fn_definition, lu_fn_domain, lu_matrix_add]` | `[lu_fn_definition(exam_scope), lu_fn_domain(exam_scope), lu_matrix_add(exam_scope)]`（mastered 也进入最终巩固）；无 `outside_scope`；`excluded` 同 F1 |
| F4 | 零时间 | `daily_minutes=5`、scope=`[lu_calc_a, lu_calc_b, lu_calc_c]`（各 est 5） | `[lu_calc_a(overdue)]` 仅 1 项；`unscheduled=[lu_calc_b(insufficient_capacity), lu_calc_c(insufficient_capacity)]`；`planned_minutes=5 ≤ 5` |
| F4b | 预算过小 | `daily_minutes=5`、存在 est=8 的单元 | `scheduled=[]`；该单元 `unscheduled(insufficient_capacity)`；`warnings=[budget_undersized]` |
| F5 | 失效来源 | `lu_stale_x` 在 scope 中 | `excluded=[lu_stale_x(stale_source)]`；绝不进入 scheduled；`warnings=[scope_partially_excluded]` |
| F6 | 证据不足 | `lu_weak_evidence` 在 scope 中 | `excluded=[lu_weak_evidence(insufficient_evidence)]`；绝不进入 scheduled |
| F7 | 薄弱前置 | `lu_fn_definition`(learning, −1d) 与 `lu_matrix_add`(mastered, −2d) 都逾期 | `[lu_fn_definition(overdue, secondary weak_foundation), lu_matrix_add(overdue)]`：薄弱单元在同为 overdue 时靠 weak 分量排前 |
| F8 | 并列 | 两个同 level/同 next_review_at/同题型/同 practice_status 的单元 | 顺序按 `learning_unit_id` 升序稳定；`reason_codes` 完全相同 |

### 4.3 fixture 文件布局与测试矩阵（后续实现计划落地）

```
evals/fixtures/plan015/
  settings.json      # 各场景 settings 输入
  units.json         # §4.1 单元快照（脱敏）
  cases.json         # 场景 → {输入, 期望 scheduled/unscheduled/excluded 的 (id, reason_codes) 序列}
```

后续实现计划的第一步是：为 `build_daily_plan` 纯函数建立以上矩阵的单元测试（RED → GREEN），并对当前 `review_queue`/`LearningSummary` 先写特征化测试（`plans/015` Maintenance notes）。

### 4.4 边界说明

- fixture 只证明**算法协议自洽与确定性**，不声称真实模型质量或真实学习效果（同 `docs/evaluation.md` 立场）。
- 所有 fixture 文本为自制公开短文本（CC0 同现有 `evals/fixtures/public` 惯例），不含私有课程资料或 Provider 凭据。

---

## 5. API / UI / 认证 / 深链

### 5.1 设置归属决策点（需维护者确认）

**推荐：per (user, course)**。理由：掌握度/作答本就是 per (user, course)（`LearningMasteryModel.user_id + course_id`）；考试范围、可用时间、题型偏好是个人学习意图，不应跨用户共享；与“单课程工作区”现状一致。实现 STOP 条件要求该决策必须先获维护者确认（`plans/015` STOP conditions）；本设计已给出推荐与理由，§7 列为开放问题 #1。

### 5.2 API 端点表（契约提案，非实现）

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/v1/courses/{course_id}/review-plan/settings` | 读取设置（含 `revision`） |
| `PUT` | `/api/v1/courses/{course_id}/review-plan/settings` | 全量 upsert 设置；`If-Match: <revision>` |
| `GET` | `/api/v1/courses/{course_id}/review-plan/daily?local_date=YYYY-MM-DD&timezone=IANA` | 确定性当日计划；参数缺省用设置值（`local_date` 缺省 = 今日） |
| `POST` | `/api/v1/courses/{course_id}/review-plan/daily/{local_date}/items/{learning_unit_id}/track` | **仅研究用**：记录 `{outcome: attempted\|completed\|skipped}`（§6.3，`tracking_enabled=true` 时生效） |

复用既有 `_principal(request)` 依赖、`CourseScope` 与 `_course_for_principal` 授权路径（同 `GET /courses/{course_id}/review-queue`）。计划**动作本身不新增端点**：完成动作走既有 practice-batch / practice-session / attempt 端点，计划项只携带深链（§5.7）。

### 5.3 请求/响应示例（含标识符与 reason codes）

`PUT /api/v1/courses/course_01HX/review-plan/settings`，`If-Match: 2`：

```json
{
  "course_id": "course_01HX",
  "exam_date": "2026-08-24",
  "timezone": "Asia/Shanghai",
  "exam_scope_ids": ["lu_fn_definition", "lu_fn_domain", "lu_matrix_add"],
  "daily_minutes": 30,
  "target_question_types": ["single_choice", "true_false"],
  "blackout_days": ["2026-08-22"]
}
```

响应（200）回显设置并递增 `revision: 3`。revision 不匹配 → 409 `settings_conflict`（返回当前 revision 供重试）。

`GET /api/v1/courses/course_01HX/review-plan/daily`（设置如上，`now_utc = 2026-08-19T02:00:00Z`）：

```json
{
  "course_id": "course_01HX",
  "local_date": "2026-08-19",
  "timezone": "Asia/Shanghai",
  "generated_at": "2026-08-19T02:00:00Z",
  "settings_revision": 3,
  "daily_minutes": 30,
  "planned_minutes": 3,
  "scheduled": [
    {
      "learning_unit_id": "lu_fn_definition",
      "label": "函数定义",
      "kind": "concept",
      "mastery_level": "learning",
      "next_review_at": "2026-08-18T02:00:00Z",
      "reason_codes": ["exam_scope", "scope", "weak_foundation"],
      "est_minutes": 1,
      "action": "practice",
      "practice_href": "/api/v1/courses/course_01HX/practice-batches",
      "links": {
        "learning": "/learning?unit=lu_fn_definition&from=plan",
        "notes": "/notes?unit=lu_fn_definition",
        "graph": "/graph?unit=lu_fn_definition",
        "qa": "/qa?unit=lu_fn_definition"
      }
    }
  ],
  "unscheduled": [
    {
      "learning_unit_id": "lu_matrix_add",
      "label": "矩阵加法",
      "kind": "concept",
      "mastery_level": "mastered",
      "next_review_at": "2026-08-21T02:00:00Z",
      "reason_codes": ["not_due"],
      "est_minutes": 1,
      "action": "practice",
      "links": { "learning": "/learning?unit=lu_matrix_add&from=plan" }
    }
  ],
  "excluded": [
    {
      "learning_unit_id": "lu_stale_x",
      "label": "失效单元",
      "reason_codes": ["stale_source"]
    }
  ],
  "warnings": []
}
```

### 5.4 幂等与更新语义

- `PUT settings`：按 `(user_id, course_id)` 全量 upsert，天然幂等；用 `If-Match: <revision>` 做乐观并发（409 `settings_conflict`），避免两个设备互相覆盖。
- `GET daily`：纯函数，同输入同输出；响应 `ETag = sha256(body)` 供浏览器/代理缓存；重复 GET 在同一个 UTC 快照内逐字节一致（§6.2 的稳定性指标）。
- 计划不直接写掌握度；一切作答仍走既有 attempt 幂等路径（`submit_practice_attempt` 每题目一次幂等 attempt）。

### 5.5 认证与授权

- 每个端点先经 `_principal(request)` 建立可信 `Principal`（`subject` + `authentication_method`，`principal.py:28`），再构造 `CourseScope(principal, course_id)`（`principal.py:46`）。
- 课程必须属于该 Principal（既有 `_course_for_principal` 校验）；读取与写入都按 `user_id = principal.subject` + `course_id` 过滤，无跨用户/跨课程路径。
- 无 Principal → fail closed（沿用现有 401/403 行为）；`tracking_enabled` 只在用户显式同意后为 true（§6.3）。
- 匿名访问、凭据、私有正文快照一律不进入本功能。

### 5.6 UI：优先动作列表（非仪表盘）

- 入口：练习页（`/learning`）新增“今日复习计划”区块，紧邻既有复习队列。
- 结构：**一个排序动作列表**（scheduled），每项显示 label、掌握等级、原因 chips（中文标签：已逾期 / 今日到期 / 考试范围优先 / 薄弱基础 / 时间不足未排入 / 不在考试范围 / 题型不匹配 / 未到期 / 来源已失效 / 证据不足 / 旧投影跳过）、`est_minutes`、进度（完成/尝试计数）与深链按钮。
- 折叠区：`unscheduled`（可练习但今日不排）与 `excluded`（不可练习）各一，展示原因，**不隐藏**。
- 设置表单：考试日期、时区（IANA 下拉）、范围多选（来自 `GET /learning-units` 的可练习单元）、每日分钟滑块（5–180，步长 5）、题型复选框（至少保留一种，与 §2.4 校验一致）、blackout 日期多选。
- 每个动作一个主 CTA（开始复习/生成并练习），不做被动分析仪表盘。

### 5.7 深链约定

当前路由为工作区内相对路径（`/learning`、`/notes`、`/graph`、`/qa`，课程经账户级 localStorage 选中，`WorkspaceShell.tsx:134-138`、`navigation.tsx:9-15`）。深链约定：

| 目标 | 当前可用约定 | 说明 |
|---|---|---|
| 练习 | `/learning?unit={id}&from=plan` | 有有效题目 → 直接进入练习会话；NEW 单元 → 预填批量生成（既有 batch 流程） |
| 笔记 | `/notes?unit={id}` | 定位到该单元对应章节/概念 |
| 概念地图 | `/graph?unit={id}` | 聚焦该学习单元对应概念 |
| 问答 | `/qa?unit={id}` | 预填与该单元相关的提问 |

`from=plan` 用于研究侧归因（§6.3 的 completed actions）。**canonical 外部深链**（路径含 course id，如 `/courses/{course_id}/learning?unit=...`）需要路由改造，暂缓并列为开放问题（§7 #4）。所有深链在 Web 端仍受既有认证与课程选中守卫约束。

### 5.8 与计划 Step 3 的验证对照

- ✅ 设置归属给出推荐 + 决策点（§5.1），请求/响应示例含标识符与 reason codes（§5.3）。
- ✅ 幂等/更新语义（§5.4）；授权规则要求当前 Principal + 课程 scope（§5.5）。
- ✅ 动作深链到 learning / notes / graph / QA 四个既有表面（§5.7）。
- ✅ 优先动作列表而非被动仪表盘（§5.6）。

---

## 6. 评测指标与小型同意制用户研究

### 6.1 离线指标（offline metrics）与阈值方法

| 指标 | 定义 | 合成 fixture 目标 | 真实数据 |
|---|---|---|---|
| `schedule_validity` | scheduled 项主原因 ∈ {exam_scope, overdue, due_today, weak_foundation} 的比例 | **1.0** | 报告，不预设阈值 |
| `scope_compliance` | 设置范围后 `scheduled ⊆ scope` 的比例 | **1.0**（§3.3 硬过滤保证） | 报告 |
| `workload_fit` | 硬：`planned_minutes ≤ daily_minutes`；软：`|planned − daily|/daily ≤ 0.1` | 硬 **1.0**；软阈值由维护者定 | 报告 |
| `reason_code_correctness` | 计划 `reason_codes` 与 fixture 期望一致的比例（§4.2 全场景） | **1.0** | 抽样复核 |
| `source_readiness` | scheduled 项 `source_status=valid` 且 `practice_status ∈ {ready, low_confidence}` | **1.0** | 报告 |
| `exclusion_correctness` | stale/证据不足/占位单元从不进入 scheduled | **1.0** | 报告 |
| `stability` | 同 `(settings_revision, local_date, UTC 快照)` → 响应 `sha256` 相同；同日重复 GET 的 scheduled/unscheduled/excluded 列表相同 | **1.0** | 抽样 |

**阈值选取方法（显式）**：合成 fixture 的目标为强制值（全部 1.0），作为实现验收门槛；真实数据阈值**不预设**，先跑 pilot 报告，再由维护者评审选定（同 `docs/evaluation.md`：无 Review 确认的最终质量阈值；任何不足保留在报告 failure code 中，不用平均分掩盖漏检）。

### 6.2 稳定性与确定性

- 指标 `stability` 验证 §3.7 的确定性保证：同一输入重复调用输出逐字节一致。
- 契约级 `GET daily` 幂等 + ETag（§5.4）使稳定性可直接由 HTTP 层测量。
- fixture 矩阵同时覆盖“相同输入重复跑”与“仅 UTC 快照推进到次日”两种情况，后者应只改变 `local_date` 相关的逾期/到期判定，不产生跳跃。

### 6.3 小型同意制用户研究（consented user study）

- **招募**：邀请制 ≤ 10 名真实学生（沿用 Plan 008 邀请容量约束），不公开招募、不收集身份外信息。
- **同意**：明确同意书（用途、采集字段、匿名聚合、可随时撤回并删除）；前端勾选 + 服务端 `tracking_enabled=true` 双确认，缺一不采集。
- **指标**（仅计划归因层）：scheduled 数、attempted 数、completed 数、`completion_rate = completed/attempted`、`skip_rate = skipped/scheduled`、单动作时长、usefulness Likert 1–5、可选一句自由反馈。
- **采集最小集**：`plan_id`、`learning_unit_id`、`outcome`、时间戳、评分。**不采集**题目、答案、解释、证据、Provider 凭据、私有课程正文。
- **存储与报告**：研究数据写 `.local/`（Git 忽略）或独立 consented 表；仅聚合报告；撤回即删该用户全部研究行。
- **运行协议**：沿用操作员验证惯例（`no-provider`/`test-double`/`live` 三态），`test-double` 结果不得称为真实模型质量。

### 6.4 合成 fixture 与真实学习结果的区分

- 合成 fixture（§4）只证明协议自洽与确定性（同 `docs/evaluation.md:56`：预计算满分只证明协议自洽，不是 E2E/质量/阈值证据）。
- 用户研究是唯一“真实学习结果”来源，且必须与合成结果分开报告；两者任何交叉声明都需维护者评审。
- 所有指标输出到 `.local/evals/plan015/` 或 `evals/reports/generated/`（Git 忽略路径），不进入公开仓库。

### 6.5 与计划 Step 4 的验证对照

- ✅ 离线指标覆盖 schedule validity、scope compliance、workload fit、reason-code correctness、source readiness、stability（§6.1）。
- ✅ 同意制小型测试测量 completed actions 与 perceived usefulness，不存不必要的学习内容/凭据（§6.3）。
- ✅ 显式给出阈值选取方法，并区分合成 fixture 与真实学习结果（§6.1、§6.4）。

---

## 7. 开放问题

1. **设置归属**：per (user, course)（推荐，§5.1）——需维护者确认后才可进入实现（STOP 条件）。
2. **NEW 单元是否默认调度**：推荐默认调度（`weak_foundation`），因为从未作答即最薄弱；可后续加开关。
3. **真实数据验收阈值**：按 §6.1 方法由维护者在 pilot 后选定。
4. **canonical 外部深链**（URL 含 course id）需路由改造，暂缓（§5.7）。
5. **`low_confidence` 单元可练习性**：推荐维持 V1 预检口径（可练习，显示 confidence note）。
6. **研究 tracking 端点**：仅同意用户、最小字段（§6.3），需确认可接受的存储边界。

## 8. Done criteria 对照（`plans/015`）

| Done criterion | 本文件 |
|---|---|
| 维护者批准的设计先于生产实现 | 本文档即设计；状态待评审 |
| Inputs / ranking / reason codes / API-UI boundaries / authorization / evaluation 全部显式 | §2 / §3 / §4 / §5 / §6 |
| 既有 mastery/review 语义不变 | §1.3（只读消费，0/1/3/7 不变） |
| 本 spike 不改生产源码、schema、生成契约 | 是（仅新增 docs 文件，§1.2） |

## 9. 引用锚点

- `docs/learning-loop.md:36-38`（掌握度与复习规则）、`:38`（UTC）、`:42-48`（脱敏 fixture 数据）、`:13-16,30-34`（题型、有效性与拒绝规则）、`:52`（不做事项）。
- `plans/015-exam-aware-review-plan.md`（Scope、Steps、STOP conditions、Maintenance notes）。
- `services/api/src/study_agent/modules/learning/mastery.py`（`update_mastery` 规则）、`scheduling.py`（`REVIEW_INTERVAL_DAYS`、UTC 校验）。
- `services/api/src/study_agent/modules/learning/service.py:1827-1888`（`review_queue`：仅到期项、`_is_legacy_zero_placeholder`、`weakness_score = 3 − value_number`、`next_review_at or now`）。
- `packages/contracts/python/src/study_contracts/learning_loop.py`：`QuestionType:39`、`LearningSourceStatus:105`、`MasteryLevel:113`、`LearningUnit:198`、`PracticeBatchRequest:274`、`ReviewQueueItem:480`、`LearningSummary:490`、`PracticeBatchSnapshot:300`。
- `services/api/src/study_agent/api/routers/learning_loop.py`（`/api/v1`、review-queue / learning-summary / practice-batches 等端点）。
- `services/api/src/study_agent/identity/principal.py:28,46`（`Principal`、`CourseScope`）；`docs/architecture.md:36`（业务查询由可信 Principal + course/document scope 构造）。
- `apps/web/src/app/WorkspaceShell.tsx:134-138`、`apps/web/src/app/navigation.tsx:9-15`（工作区内路由 `/learning` 等）；`apps/web/src/features/learning/LearningSummary.tsx`（现有复习队列 UI 事实）。
- `docs/evaluation.md`（数据边界、三态模式、无预置最终阈值）、`docs/development.md`（TDD 与私有资料边界）。
