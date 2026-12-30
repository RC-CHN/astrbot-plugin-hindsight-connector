# Changelog

## v0.4.2

- 定期摘要同步前严格校验统计响应中的整数节点数，避免 404/204/空响应误清空已保存摘要；分离停用与活跃会话轮转配额并修复并发刷新与缓存回写竞态。
- 隔离 Outbox 单任务与单会话异常，避免坏数据或空配置字段阻塞其他会话；区分已提交与未提交的暂停批次、在 404 时淘汰 Bank 缓存、刷新逐条任务退避时间戳，并补充 SQLite 索引与安全关闭锁。
- 过滤已取消或报错结束的 Agent 轮次与 `_turn_continuation` 内部续跑消息；识别平台非唯一占位 `message_id`；采集阶段跳过身份/时间模板提醒并优先保障用户原话预算。
- 加固端点校验（拒绝无用户名仅含密码的 URL userinfo）与路径安全；转义召回内容中的 `</hindsight_memory>` 和伪造来源头，修复群聊摘要大小写绕过与卡片时间布尔值处理。
- 优化清理扫描：缺失原文不再消耗模型审核名额、支持带代码围栏的 JSON 输出、固定重复项基准并在原基准消失时自动迁移、停用会话即时中止原文拉取；修复记忆手账失败召回快照隐藏与时区/焦点边界。

## v0.4.1

- 关联图谱支持拖动节点、平移画布、缩放和复位。拖动时连线跟随，其他节点会让开。触屏和键盘也能调整节点位置。
- 记忆手账切页时保留导航栏，为异步加载的图表和列表预留空间，减少页面跳动。概览和图谱改用 Seio 举放大镜的表情。
- 统一会话选择、清理计划、输入框和弹窗的样式。执行时间按 24 小时制分别选择小时和分钟，支持键盘操作和系统的减少动态效果设置。

## v0.4.0

- 在 AstrBot 仪表盘新增「记忆手账」，展示写入趋势、类型占比、实体共现、召回耗时和清理记录。可按会话浏览、搜索和追溯原文。
- 每个会话可单独配置每日或每周清理，支持手动预览、AI 辅助审核、同源重复归档、恢复和失败整合重试。所有自动操作默认关闭。
- 新增 Seio 图标与表情，更新 `/hmem` 卡片和帮助页，精简提示文字。

## v0.3.3

- 主动工具沿用单个 query 参数和每轮两次上限。仅在 AstrBot 提供群聊检索工具时，提示模型优先用群聊原文核对近期发言。长期检索使用模型选择的当事人和事件，不再自动拼接提问者信息。
- 自动召回和主动工具共享本轮已展示的记忆及来源，跳过重复摘要与事实。并行调用只返回一次相同内容，未装入的条目仍可补查。
- 召回结果提示模型区分提取记录、本人意愿和机器人自报。检索状态区分无新增、超出预算、未命中和超时。
- 卡片渲染依赖兼容 Pillow 13，保留对 11 和 12 的支持。

## v0.3.2

- 提取和观察整合优先保留本人纠正、拒绝和有后续价值的互动，区分代报名、本人意愿、机器人自报和独立验收，减少重复提醒与状态播报。
- 定期摘要预置改为最多 8 条，目标 650～850 字符。群聊按本次摘要的来源核对参与者 ID，聊天按整行装入，跳过超长条目。
- 自动识别旧版默认规则，保留自定义内容。已启用的旧预置摘要在升级后重建一次，会调用 Hindsight 的模型。原始记忆不重提取，日常对话不增加模型调用。

## v0.3.1

- 自动召回并行执行主题和上下文检索，保留主题前三条，用加权倒数排名补充其余结果。
- 对明确的回复引用提取关键词，依据平台账号识别机器人自身的 @。检索按记忆及直接来源去重。
- 两路共享原预取截止时间，任一路失败仍使用另一份结果。召回卡片分别展示两路状态。主动工具、写入及摘要规则保持不变。

## v0.3.0

- 默认 4 秒自动召回上限，高优先级钩子异步预取，与后续请求准备重叠；查询变化沿用原截止时间，启停与重载取消旧读取。
- 普通召回与保存摘要独立显示命中、超时、失败和耗时，明确区分仅摘要注入。
- 短追问补最多两个已有可见上下文块，保留角色与归属，限制查询字节预算。
- 增加当前会话受控检索工具，每轮最多两次、默认 8 秒，不采集工具返回。
- 记忆按完整条目装填，保留类型、日期和身份来源；省略独立实体状态查询。
- 默认空闲合批时间缩短至 15 分钟；已有配置不自动覆盖。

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
