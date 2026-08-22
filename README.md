# Job Application Skill｜求职工作流

An evidence-first Codex Skill for observing job openings, evaluating whether they are worth pursuing, selecting traceable candidate evidence, and drafting channel-aware outreach under V3.2 rules.

这套仓库已从单一评分表升级为完整求职工作流：

- 先区分已验证事实、合理推断和未知项；
- 用 balanced `G / M / N / V / P / R / Q` 合同分开硬门槛、任务匹配、AI-Native 程度、机会价值、可行性与证据完整度；
- 用 V3.2（规则）生成和审计短首触、BOSS 推进版、跟进、定向长文与开放岗位主张；
- 用追加式事件记录观察、评估、授权、投递和结果；
- 未经明确授权，不发送消息、不投递、不上传简历。

## Repository layout

```text
skills/job-application/
├── SKILL.md
├── agents/openai.yaml
├── references/
│   ├── event-schema.md
│   ├── example-patterns.md
│   ├── outreach-v3.2.md
│   ├── scoring-input.example.json
│   ├── scoring-v2.md
│   ├── scoring-v3-balanced-mnvp.md
│   └── scoring-v3-input.example.json
└── scripts/
    ├── append_event.py
    ├── batch_jobs.py
    ├── score_job.py
    └── validate_outreach.py
```

## Install

Copy `skills/job-application` into your Codex skills directory:

```powershell
$destination = Join-Path $HOME ".codex\skills\job-application"
New-Item -ItemType Directory -Force -Path $destination | Out-Null
Copy-Item -Recurse -Force .\skills\job-application\* $destination
```

Then invoke it explicitly with `$job-application`, or ask Codex to score a JD, prioritize opportunities, draft outreach, or apply V3.2（规则）.

## Deterministic checks

Python 3.10+ is sufficient; runtime scripts use only the standard library.

```powershell
python .\skills\job-application\scripts\score_job.py `
  .\skills\job-application\references\scoring-v3-input.example.json

python .\skills\job-application\scripts\batch_jobs.py `
  path\to\batch.json --limit 30 --round-number 1

python .\skills\job-application\scripts\validate_outreach.py `
  --channel short_first_touch path\to\draft.txt

python .\skills\job-application\scripts\validate_outreach.py `
  --channel boss_progressive path\to\boss-draft.txt

python -m unittest discover -s tests -v
```

`short_first_touch` 保留原有 160–260 字、岗位判断 + 最强证据 + 低成本问题的合同。新增的 `boss_progressive` 用于更完整的 BOSS 首轮推进正文：个人站 HTTPS 首页与本岗相关内容范围前置，第二非空行使用已核验称呼，随后写岗位吸引点、2–4 条承担不同证明责任的真实证据、对本岗的具体贡献和自然收尾；不强制问号或二选一。

BOSS 批量交付或岗位卡还应在**可复制正文之外**单列 `BOSS 一键直达｜公司 · 岗位：当前职位详情 source URL`。该 URL 是交付元数据，不进入发给招聘者的正文，也不由正文 validator 校验；生成交付前应从当前职位页核验其仍为直接职位详情入口。

## Data boundary

This repository contains only generic rules, patterns, and sample inputs. Real resumes, candidate evidence, job snapshots, outreach drafts, and event ledgers are intentionally excluded; keep them in a private workspace unless you deliberately choose to publish them.

## MIT License

This project is open sourced under the [MIT License](LICENSE).

## Scoring contract versions

New evaluations use [`scoring-v3-balanced-mnvp.md`](skills/job-application/references/scoring-v3-balanced-mnvp.md):

```text
R = 0.35M + 0.15N + 0.30V + 0.20P
```

`G` is an independent semantic gate with evidence reasons; M/R never infer it. To qualify, `Pass` additionally requires `M>=65, R>=68`, while `Stretch` requires `M>=60, R>=72`. Both require a complete JD, verified candidate eligibility, deduplication, and either verified current full-time HC or conflict-free active HC evidence no more than 14 days old with an explicit full-time basis. Recent evidence is shortlist-only: results set `needs_pre_send_reopen=true` even when numeric qualification fails, and the page must be reopened before any send or application. JSON decimals remain exact through context-independent rational arithmetic and `ROUND_HALF_UP` scoring. Non-critical unknowns use neutral 50 and lower `Q`; critical unknowns monotonically narrow G to `Unknown` (and a known critical failure narrows it to `Fail`). Batch rounds require an immutable, full-precision cohort digest and the complete prior ranked-window ID history: round N must provide exactly the first `(N-1)*30` qualified IDs in rank order, and the qualified cohort must reach that round's start, so an empty history or undersized cohort cannot skip ahead. Jobs are first filtered for qualification, then sorted deterministically by R/M/P/Q/verification time/stable ID and sliced as ranks 1–30, 31–60, and so on, without weakening qualification to fill a round. A partial non-final window (`limit<30`) must be completed before advancing. Qualified jobs are separately labeled as precision, priority, probe, or strategic-stretch actions.

[`scoring-v2.md`](skills/job-application/references/scoring-v2.md) and its interval-based example remain supported for historical reproduction. `score_job.py` dispatches by the exact `schema_version`; v2 history and the outreach V3.2 contract remain independent.

## Legacy v1 scoring model

The original M/N/V/P model and [`scoring-template.md`](scoring-template.md) remain available for historical comparison. Do not use the legacy formula for new work.

### 求职机会四维评分模型 v1

一套用于评估求职机会的轻量评分框架。核心思路是把“公司是否值得去”和“当前是否容易被录用”拆开，避免因为公司方向理想，就高估当下的录用概率。

模型保留 4 个独立总分：

| 分数 | 含义 | 回答的问题 |
|---|---|---|
| M | JD／能力适配 | 我能不能完成这个具体岗位？ |
| N | 公司 AI-Native 程度 | AI 是核心生产力，还是宣传层？ |
| V | 综合职业价值 | 拿到 Offer 后值不值得去？ |
| P | 当前录用可行性 | 以我现在的条件，进入概率有多高？ |

最终使用 V 和 P 计算投递优先级 R：

```text
R = V × 65% + P × 35%
```

## 使用方法

1. 为每个维度打 0–100 分。
2. 按表中权重计算各项加权总分。
3. 应用对应的封顶规则。
4. 用 V 和 P 计算最终投递优先级 R。
5. 在信息不足时明确标注“待验证”，不要用主观乐观填补空缺。

可直接复制 [`scoring-template.md`](scoring-template.md) 评估一个具体机会。

## 1. JD／能力适配 M

衡量“你能不能完成这个具体岗位”，建议 6 个维度：

| 维度 | 权重 |
|---|---:|
| 硬性资格：学历、年限、身份、语言 | 20 |
| 核心职责匹配 | 25 |
| 已有项目证据 | 20 |
| 行业知识迁移 | 15 |
| 技术栈与工具能力 | 10 |
| 职业叙事一致性 | 10 |

**封顶规则：**

- 生产级 Python/C++、CUDA、ROS、K8s 为核心而候选人缺少相关经验：最高 45 分。
- 明确要求 3–5 年且不是“优先”：最高 55 分。
- 没有具体 JD：只能给“方向匹配分”，最高 60 分。
- “经验不限/应届”且职责可迁移：不扣年限分。
- AI Coding 原型能力可支持产品型 FDE，但不能替代生产工程经验。

## 2. 公司 AI-Native 程度 N

衡量 AI 是不是公司真正的生产力和产品核心，而不是宣传层：

| 维度 | 权重 |
|---|---:|
| AI 是否决定核心产品价值 | 25 |
| 是否重构客户工作流 | 20 |
| 数据、评测与反馈飞轮 | 15 |
| Agent 工具调用与行动能力 | 15 |
| 收入是否直接来自 AI 结果 | 15 |
| 组织和产品迭代是否 AI-Native | 10 |

**分档：**

- 85–100：没有 AI，公司产品基本不成立。
- 70–84：AI 是主产品，但仍有较多人工交付。
- 55–69：AI-first 转型公司。
- 40–54：传统产品增加 AI 模块。
- 40 以下：AI 主要是营销表述。

仅增加聊天框、RAG 或“大模型功能”的公司，原则上不超过 55 分。

## 3. 综合职业价值 V

这是“拿到 Offer 后值不值得去”，不考虑录用概率：

| 维度 | 权重 |
|---|---:|
| JD／能力适配 M | 20 |
| AI-Native 程度 N | 15 |
| 公司增长与股权红利 | 20 |
| 现金薪酬 | 15 |
| 职业资本与未来选择权 | 15 |
| 老板、团队质量及岗位话语权 | 10 |
| 城市 | 5 |

示例城市偏好分：

- 上海：100
- 深圳、杭州：85
- 北京、宁波、广州：65
- 其他城市单独判断

这里要特别惩罚：岗位名很好听，但实际是项目催办、传统售前或低权限协调岗。

## 4. 当前录用可行性 P

必须独立计算：

| 维度 | 权重 |
|---|---:|
| 当前是否有匹配全职 HC | 20 |
| 是否通过硬门槛 | 25 |
| 简历证据是否足够 | 20 |
| ATS 与职业叙事是否顺畅 | 15 |
| 邮箱、内推、现场等渠道质量 | 10 |
| 竞争强度 | 10 |

**封顶规则：**

- 没有当前 HC：最高 35。
- 只有实习岗，但候选人要全职：最高 45。
- 3–5 年硬门槛：最高 55。
- 强编码门槛明显不符：最高 40。
- 应届/经验不限、职责匹配且有直接入口：才有机会达到 60 以上。

## 最终投递优先级

```text
投递优先级 R = 综合职业价值 V × 65% + 当前录用可行性 P × 35%
```

| R | 建议动作 |
|---:|---|
| 70 以上 | 立即定制投递 |
| 60–69 | 重点冲刺 |
| 50–59 | 内推、现场或创始人直联 |
| 50 以下 | 等待新 HC，不投入大量时间 |

一个现实的结果可以是：**AI-Native 92、JD／能力适配 85、综合职业价值 86，但当前录用可行性只有 20**。这并不矛盾：方向很合适，不代表现在容易进入。

## 使用边界

- 这是决策辅助模型，不是录用概率预测器。
- 分数质量取决于 JD、公司信息、候选人证据和招聘渠道信息的质量。
- 封顶规则用于阻止明显不符合现实的高分，但不能替代人工判断。
- 城市偏好属于个人参数，使用时应按自己的优先级调整。
