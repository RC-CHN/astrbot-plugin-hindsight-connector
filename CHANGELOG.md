# Changelog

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
