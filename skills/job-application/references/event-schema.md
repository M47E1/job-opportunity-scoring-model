# 求职事件模式 v1

使用 JSON Lines 保存追加式事实。已有行不得编辑、删除、重排或覆盖；修正通过新事件引用旧事件完成。报告、范例卡、排行榜和看板均为可重建投影。

## 必填字段

```json
{
  "schema_version": "job-application-event/1.0",
  "seq": 1,
  "event_id": "evt-...",
  "recorded_at": "2026-08-17T13:07:00Z",
  "actor_id": "user|assistant|system|external:<id>",
  "event_type": "example.captured",
  "entity_id": "example-...",
  "parent_event_id": null,
  "lineage": {
    "thread_id": "... or null",
    "source": "user_message|file|job_page|manual",
    "source_event_id": null
  },
  "payload": {}
}
```

要求：

- `seq` 从 1 开始严格递增；
- `recorded_at` 使用带时区的 ISO 8601 时间；
- `event_id` 全局唯一；
- `actor_id` 记录是谁做出观察或判断；
- `parent_event_id` 和 `lineage.source_event_id` 明确派生关系；未知时写 `null`，不要省略；
- `payload` 保存该事件本身的事实，不覆盖父事件。

## 推荐事件类型

| 事件 | 阶段 | 含义 |
|---|---|---|
| `job.observed` | Observe | 保存职位来源、JD、时间与当前状态 |
| `candidate.evidence_confirmed` | Observe | 保存用户确认或文件核验的候选人证据 |
| `job.evaluated` | Evaluate | 保存 G/F/O/A、区间、置信度和模型版本 |
| `example.captured` | Observe | 保存用户提供的原始范文 |
| `example.annotated` | Evaluate | 保存用途、修辞动作、优点与风险 |
| `draft.created` | Evaluate | 保存草稿及使用的证据事件 ID |
| `draft.reviewed` | Evaluate | 保存 V3.2 检查结果 |
| `apply.approved` | Apply | 保存用户对具体目标和动作的授权 |
| `apply.executed` | Apply | 保存外部动作结果与不可变标识 |
| `outcome.recorded` | Observe | 保存回复、面试或 Offer 等结果 |
| `event.corrected` | Observe | 指向错误事件并追加正确内容，不改旧行 |

## 追加工具

使用：

```powershell
python scripts/append_event.py path/to/events.jsonl `
  --event-type outcome.recorded `
  --actor-id user `
  --entity-id application-example `
  --parent-event-id evt-parent `
  --payload-file path/to/payload.json
```

执行前确认用户授权记录该本地事件。该工具只追加一行，不修改既有证据。
