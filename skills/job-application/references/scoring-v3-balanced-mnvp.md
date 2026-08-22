# 求职机会评分合同 v3：Balanced M/N/V/P/R

- **输入标识**：`job-opportunity-score-input/3.0`
- **结果标识**：`job-opportunity-score-result/3.0`
- **目标**：用可比较的单点分做每轮岗位筛选；不是录用概率预测器。
- **历史边界**：v2 区间合同继续有效。不得用 v3 静默改写 v2 结果。沟通稿仍由 V3.2（规则）独立审计。

## 1. 关键核验项与 G

每个岗位必须显式记录关键核验项。布尔项只能是 `true`、`false` 或 `null`；HC 允许“当前已核验”与“近期活跃但发送前必须重开”两层证据：

| 字段 | 含义 |
|---|---|
| `complete_jd` | 当前岗位有完整、可读的 JD，而不是职位卡或旧摘要 |
| `current_fulltime_hc` | 已核验当前开放的是全职 HC |
| `recent_active_hc` | 当 `current_fulltime_hc=null` 时可使用的近期观察对象；不能称为 current |
| `candidate_eligibility` | 身份、不可豁免资格和核心生产能力已核验且不存在明确缺口 |
| `deduplicated` | 已按稳定岗位标识去重 |

`G` 是基于 JD 与候选人证据作出的独立语义判断，输入必须包含 `status`（Pass／Stretch／Fail／Unknown）和非空 `reasons`。M 与 R 不反推或改写 G。关键核验项只允许单调收窄 G：

1. 人工 G 已为 `Fail`，任一普通关键项为 `false`，或 `current_fulltime_hc=false`：有效 G 为 `Fail`。
2. `recent_active_hc` 只有同时满足以下条件时才可替代 `current_fulltime_hc=null` 进入 shortlist：`status=active`、`observed_at` 未超过自身 `max_age_days`、`1 <= max_age_days <= 14`、`fulltime_basis` 非空，且 `inactive_signals`／`non_fulltime_signals` 均为空。
3. 近期证据出现 inactive／non-full-time 冲突时为 Fail；证据过期、状态未知、缺少全职依据或两种 HC 证据均缺失时为 Unknown。
4. 普通关键项均为 `true` 且任一 HC 路径通过时，保留人工 G 的 `Pass` 或 `Stretch`，不因数值升降级。

结果同时保留输入的 `semantic_gate` 与关键核验收窄后的有效 `gate`。使用近期活跃 HC 时，结果明确输出 `hc_evidence.mode=recent_active` 与 `needs_pre_send_reopen=true`；该标记由 HC 证据模式直接决定，即使岗位未通过 M/R 数值资格也不得清除。近期证据只授权 shortlist qualification，不证明当前 HC，发送或投递前仍必须逐页重开。使用 `current_fulltime_hc=true` 时该标记为 false。无论哪种证据，外部发送仍需用户对具体动作授权。

进入合格轮次还要单独通过数值资格规则：`Pass` 必须 `M >= 65, R >= 68`；`Stretch` 必须 `M >= 60, R >= 72`。例如人工 G 为 Stretch 且 `M=63, R=75` 时合格；人工 G 为 Pass 但 `M=70, R=67` 时不合格，G 本身仍是 Pass。可豁免的正式年限缺口可以判断为 Stretch；生产 AI 开发等岗位的核心能力明确不具备时，应将人工 G 或 `candidate_eligibility` 设为 Fail，高 N 或 V 不能覆盖。

## 2. 四个主分

各子项输入为 `0–100` 的有限数值，或在非关键信息未知时输入 `null`。权重合计均为 100。

### M：任务与证据匹配

| 字段 | 权重 |
|---|---:|
| `core_task_fit` | 35 |
| `direct_evidence` | 30 |
| `domain_technical` | 15 |
| `cross_functional_delivery` | 10 |
| `scope_narrative` | 10 |

### N：AI-Native 程度

| 字段 | 权重 |
|---|---:|
| `ai_product_centrality` | 30 |
| `workflow_reconstruction` | 25 |
| `data_evaluation_loop` | 20 |
| `agent_actionability` | 15 |
| `ai_native_operations` | 10 |

### V：机会与职业价值

| 字段 | 权重 |
|---|---:|
| `role_scope` | 25 |
| `career_capital` | 25 |
| `team_manager` | 20 |
| `comp_equity` | 15 |
| `company_customer_reality` | 10 |
| `location_lifestyle` | 5 |

### P：当前进入可行性

| 字段 | 权重 |
|---|---:|
| `current_hc_freshness` | 30 |
| `channel_access` | 25 |
| `ats_positioning` | 20 |
| `material_readiness` | 15 |
| `competition` | 10 |

HC 关键门槛由已核验的 `current_fulltime_hc`，或满足第 1 节全部条件的 `recent_active_hc` 支持；后者仍不等于当前 HC。`current_hc_freshness` 是门槛通过后对时效和活跃度的 P 子分，不能反过来替代任一关键证据路径。`material_readiness` 与 `competition` 均按“越高越有利”打分。

## 3. 未知项、Q 与取整

- 非关键子项未知时填 `null`。计算分数时固定按中性值 `50` 代入，同时列入 `unknown_fields`。
- 不再允许用 `{ "min": 0, "max": 100 }` 或其他区间表达未知。v3 的子项若不是数值或 `null`，输入无效。
- `Q` 是非关键项证据完整度：四个维度中已知子项权重之和除以 4，范围为 `0–100`。
- `Q >= 85` 为 High，`65–84` 为 Medium，低于 65 为 Low。Q 单列，不乘入 R。
- JSON 小数从原始数值 token 直接解析为十进制定点数；各主分使用不受运行时 Decimal 默认 precision 影响的精确有理算术，并按 `ROUND_HALF_UP` 取整。R 严格使用这四个已发布主分代入公式，再按同一规则取整。不得先转为二进制浮点、依赖有限默认上下文或使用银行家舍入；例如 `64.4999999999999999999999999991` 仍必须取整为 64，不能塌缩为 `64.5`。

最终优先级：

```text
R = 0.35M + 0.15N + 0.30V + 0.20P
```

## 4. 稳定标识与核验时间

- `job_id` 必须是稳定、非空、无首尾空格的岗位标识。优先使用平台职位 ID；否则使用不会随标题轻微变化的规范化组合键。
- `verified_at` 与近期 HC 的 `observed_at` 必须使用严格 RFC 3339 date-time（固定 `YYYY-MM-DDTHH:MM:SS`，可带 1–6 位小数秒，结尾为 `Z` 或 `±HH:MM`），例如 `2026-08-21T09:00:00+08:00`。ISO week date、空格分隔或超过 6 位小数秒等变体无效。批次时间排序使用已经通过同一合同校验的 `verified_at`。
- 同一批次内 `job_id` 必须唯一。去重是观察阶段的事实，不由排序脚本猜测。

## 5. 30 岗位分轮

每轮先只保留通过 G 与数值资格规则的岗位，再严格排序：

```text
R 降序 → M 降序 → P 降序 → Q 降序 → verified_at 降序 → job_id 升序
```

批次必须带非空 `round_id`、与 `jobs` 的规范化内容完全匹配的 `cohort_digest`，以及 `prior_selected_job_ids`。Digest 的数字规范化直接基于完整 Decimal tuple，不得用会受默认 precision 影响的 `normalize()`；任一有效数位不同都必须改变 digest。先用 `--cohort-digest-only` 生成 digest；后续轮次必须复用同一不可变 cohort，新增、删除或改写岗位都会让旧 digest 校验失败。第 1 轮的 prior 列表必须为空；第 N 轮的 prior 列表必须严格等于排序后前 `(N-1)*30` 个合格岗位 ID，且保持全局排名顺序。空列表、缺项、乱序、当前／未来窗口 ID 都会拒绝，不能只凭 `round_number` 跳过历史选择。

排序后按固定的 30 名窗口和 `round_number` 切片：第 1 轮为 1–30、第 2 轮为 31–60，依此类推。请求第 N 轮前，合格岗位数必须至少达到该轮起点前的数量 `(N-1)*30`；因此 5 个合格岗位不能请求第 2 轮，35 个不能请求第 3 轮。`--limit` 只限制该固定窗口内本次返回的数量，不能改变后续轮次的起始全局排名。若某个非最终窗口用 `limit < 30` 只取了部分岗位，就不能进入下一轮；必须先完成该固定窗口，才能如实提供下一轮要求的完整 prior 列表。不合格岗位先过滤，只记录在 `unqualified_job_ids`，不占名额，也绝不为凑满 30 个而降低门槛；此前排名记录在 `prior_round_job_ids`，本次已提供的历史选择记录在 `prior_selected_job_ids`，当前窗口之后的排名记录在 `deferred_job_ids`。

合格后的投入强度不等于资格本身：

| 条件 | 动作层 |
|---|---|
| `Pass, R >= 80` | `precision_application`：定制 CV，并优先负责人或高质量渠道 |
| `Pass, 74 <= R < 80` | `priority_outreach`：定向 CV 与 V3.2 短首触 |
| `Pass, 68 <= R < 74` | `probe_first_touch`：先低成本首触，有回复再加大投入 |
| 合格 `Stretch` | `strategic_stretch`：必须使用直接证据和更强渠道 |

## 6. 运行

单岗位：

```powershell
python scripts/score_job.py references/scoring-v3-input.example.json
```

批次输入使用 `job-opportunity-batch-input/1.0`，包含 `round_id`、`cohort_digest`、`prior_selected_job_ids` 和 v3 `jobs` 数组：

```powershell
python scripts/batch_jobs.py path/to/batch.json --limit 30 --round-number 1

# 首次准备 manifest 时只打印 cohort digest，不执行评分分轮
python scripts/batch_jobs.py path/to/batch.json --cohort-digest-only
```

脚本只负责合同校验、算术和确定性排序。JD、HC、候选人证据与公司信息仍需保留来源和核验时间。
