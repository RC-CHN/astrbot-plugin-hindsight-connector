# Changelog

## v0.2.6

- 增加可选的会话定期总结，按 UMO 自动维护 Hindsight Mental Model；默认每 12 小时检查，有新记忆才刷新。
- 提供可编辑的预置总结提示词、周期和长度配置；空提示词回退默认，修改后安全清除旧摘要并自动重建一次。
- 增加管理员 `/hmem summary [页码]` 图片查看和 `/hmem refresh` 异步刷新，状态卡显示摘要状态与同步问题。
- 总结与普通召回共享 4800 字符的临时尾部注入，聊天不运行 Reflect；启停同步远端计划，重启后继续处理已移出白名单的计划。
- 增加生命周期、真实 AstrBot 缓存前缀和临时 Hindsight Bank 的端到端测试。


## v0.2.5

- Attribute the bot's own final answers to AstrBot self_id, separately from human participants, in retained material and metadata.
- Clarify assistant-reported work and chronological task completion in extraction and observation rules without changing chat prompts or recall injection.
- Upgrade exact v0.2.4 defaults while preserving custom observation and consolidation strategies.
- Add live cross-batch pending/completed task coverage and document automatic processing versus manual maintenance.
- Cancel unfinished collection across plugin reloads so an earlier instance's late callbacks cannot repopulate cleared state.

## v0.2.4

- Preserve platform-scoped participant IDs in group and private memory material, distinguishing current input, quoted/context authors and assistant answers.
- Keep personal attribution through extraction and observation consolidation; distinguish identical nicknames, renamed accounts and unknown authors.
- Include current group speaker identity in recall queries and temporary tail injection while preserving historical cache prefixes and UMO isolation.
- Upgrade only exact plugin defaults, preserving custom extraction/consolidation policies and immutable queued requests.
- Add unit, AstrBot compatibility and isolated live tests covering multi-participant attribution, consolidation and recall using AstrBot-generated group context.

## v0.2.3

- Count memory rounds at new user-message boundaries; tool traffic and existing history do not add rounds. Keep AstrBot core unchanged.
- Preserve message time, timezone, source and conversation identities separately from capture/upload time, including legacy SQLite migration.
- Remove only a verified configured prompt template from memory material and recall queries; leave provider prompts and cache prefixes unchanged.
- Use Hindsight custom extraction rules for useful preferences, decisions, scoped commitments and project outcomes; keep bounded documents together during extraction.
- Upgrade only untouched plugin defaults, preserving customized banks, existing memories and immutable queued requests.
- Verify AstrBot 4.28.0 and 4.29.0-beta.1 compatibility and isolated live extraction, consolidation, metadata and recall.
