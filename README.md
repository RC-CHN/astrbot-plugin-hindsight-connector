# AstrBot Hindsight Connector

按 **UMO 白名单**启用的 AstrBot 长期记忆插件。支持私聊、群聊，每个 UMO 独立使用一个 Hindsight Bank。

默认仅处理机器人参与的一轮对话：从准备好的模型输入获取新材料，并在 Agent 完成时核对真实上下文。不会监听全量群消息，也不会读取机器人未看到的文件或聊天记录。

## 安装与配置

要求 Python 3.12+、AstrBot `>=4.29.0-beta.1,<5`，使用 AstrBot 内置 Agent runner。已针对 AstrBot 4.29.0-beta.1 的真实源码测试事件注册、工具执行器和历史序列化。第三方 Agent runner 如果不提供相同完成事件和上下文，不能保证采集。

仓库目前为 private。可以在有仓库权限的电脑下载 ZIP，再通过 AstrBot 插件管理上传安装；也可以让 AstrBot 运行账户配置 GitHub 访问权限后从仓库安装。不要把 GitHub Token 写进插件配置或仓库 URL。

标准插件入口为 `main.py`，依赖见 `requirements.txt`，元数据在 `metadata.yaml`，WebUI 配置由 `_conf_schema.json` 提供；不修改 AstrBot 本体。

1. 填写 Hindsight **API 服务根地址**和 **Hindsight API Bearer Key**，然后重载插件。这里不是控制台地址，也不是 NewAPI 的模型密钥。
2. 在目标私聊或群聊中，由 AstrBot 管理员执行 `/hmem enable`。也可以把 `/sid` 显示的完整 UMO 填入白名单。
3. 用 `/hmem status` 查看当前会话的 Bank、增量缓冲和提取状态。

白名单默认为空，不会对任何会话调用 Hindsight。匹配完整 UMO，不支持通配符；如果 AstrBot 的 `unique_session` 将群聊按成员拆分，记忆也遵循这个拆分。`/reset`、`/new` 或更换人格不改变相同 UMO 的 Bank。

## 默认行为

| 配置 | 默认值 | 含义 |
| --- | --- | --- |
| `umo_whitelist` | `[]` | 明确启用的完整 UMO |
| `batch_rounds` | 15 | 含新材料的已完成对话轮数 |
| `idle_minutes` | 30 | 最后一轮完成后的空闲分钟数 |
| `batch_chars` | 6000 | 过滤、去重、裁剪后的增量字符数 |
| `recall_top_k` | 5 | 每轮最多注入的记忆条数 |
| `recall_max_tokens` | 1200 | Hindsight 召回预算，不含包装说明 |
| `recall_timeout_seconds` | 2 | 召回超时后继续正常聊天 |
| `remember_tool` | `true` | 在白名单会话提供无参数记住工具 |

15 轮、30 分钟空闲、6000 字符**任一满足就合批**，只提交增量。后台扫描间隔最多约 10 秒；Agent 运行时暂停该会话合批，完成后重新开始空闲计时。一次包含多次工具调用的 Agent 任务只算一轮。重启后继续处理已落盘的缓冲和队列。

字符数不是 token 数。统计只涵盖符合采集条件的输入和最终回答；工具结果、思考过程、系统提示词一开始就不进入字符统计。单轮材料上限约 6000 字符（另有少量分隔符），单个上传文档上限 12000 字符；积压过大时分批。

## 原材料与成本

保留当前请求中机器人确实见到的新用户文本、普通文本上下文，以及成功完成的最终回答。AstrBot 自身注入的群聊上下文可以成为材料，但插件不会自行补取聊天记录。

以下内容全部排除：工具调用参数、所有工具返回、工具期间的中间回复、推理内容、系统提示词、图片和音频二进制、插件召回的记忆。Agent 工作通常只留下“用户要求做什么”和“最后回复说做了什么”，不会把读文件或编辑工具的原始结果上传。

长代码块折叠成明确的省略标记，超长单行和整轮文本按固定规则裁剪；不会为了省 token 再调用一个 LLM 做摘要。Hindsight 用 `concise` 模式提取事实，并在新 Bank 开启自动观察整合；已有 Bank 的自定义配置不会被覆盖。事实提取和观察整合本身仍会使用 Hindsight 配置的模型。

不会导入过去的整段历史。若初始输入在 Agent 上下文压缩后已经消失，保守地跳过该部分，避免把未实际提供给最终上下文的内容补回。Agent 运行过程中额外插入、但未经过本轮请求钩子的新输入，目前也不额外采集。重复的普通上下文块按内容去重，新发生的用户发言按消息身份区分。

## 召回与缓存

每轮用当前用户文本直接调用 `recall`，不做查询改写，不自动调用 `reflect`。召回先追加在 `extra_user_content_parts` 尾部；Agent 开始时，把该轮的召回块移到当前用户消息的图片、音频等所有内容之后。系统提示词和此前历史不改写，同一个 Agent 任务内使用固定的召回结果，工具定义也保持稳定。结果另外受本地 4800 字符上限约束。

召回内容带临时标记，历史保存时自动去掉。采取的取舍是：保护系统提示、工具定义和更早历史的稳定前缀，接受**上一轮召回注入位置之后**的部分可能无法复用缓存；不把损失扩散到更早对话。同一轮 Agent 内不重新检索或替换记忆。模型服务是否命中缓存还取决于模型、服务端策略、有效期和 AstrBot 其他插件的行为；插件不能保证服务端命中率。前缀一致性与多模态尾部位置均有真实 AstrBot 类型的回归测试。

## 命令和工具

管理命令仅限 AstrBot 管理员，并始终作用于发出命令的当前 UMO。

| 命令 | 行为 |
| --- | --- |
| `/hmem status` | 查看启用情况、Bank、待合批字符数和任务状态 |
| `/hmem enable` | 将当前 UMO 写入白名单并保存配置 |
| `/hmem disable` | 停止该 UMO 的采集、召回和后续提交，保留已有数据 |
| `/hmem flush` | 安排现有增量提交；有进行中的对话时等最终回复 |
| `/hmem retry` | 重新尝试当前 UMO 的失败或阻塞任务 |

LLM 工具为 `remember_current_context()`，JSON 参数为 `{}`，不接收摘要、内容、UMO 或 Bank。用户要求“记住”时，模型可以调用它；它只标记**当前轮成功结束后提交**，因此包含最终回复。工具确认的是安排处理，并不声称已经完成提取。是否调用工具取决于当前模型；管理员可直接使用 `/hmem flush`。

停用不能撤回已经被 Hindsight 接收的后台任务，也不会删除服务端记忆。

## 持久化与故障处理

本地状态放在 AstrBot 官方插件数据目录：`data/plugin_data/astrbot_plugin_hindsight_connector/memory.sqlite3`。数据库保存实例身份、增量去重记录及 outbox；不要随意删除，否则会生成新的实例身份和 Bank 映射。仓库、插件目录内不存放运行数据。

每批使用固定 `document_id` 和客户端生成的 `operation_id`，网络超时重试完全相同的请求。需要 Hindsight 支持客户端异步操作 ID 去重；内网服务已提供该接口。无法确认操作身份时暂停该批，不自动换新 ID 重交。接口故障按退避重试，连续 5 次提交故障后等待 `/hmem retry`；状态查询的临时故障继续低频查询，避免重新提取。

状态依次为本地排队、Hindsight 提取中、已完成，另有失败/阻塞。只有服务端报告提取完成才清除本地批次正文，保留轻量去重记录和统计。SQLite 清空字段不是磁盘安全擦除；正常保护 AstrBot 数据目录即可。观察整合是 Hindsight 后续后台工作，**提取完成不等于观察整合完成**。

API 密钥在 WebUI 中使用 `secret` 字段遮罩；AstrBot 仍按自身机制保存插件配置，遮罩不等于加密存储。日志不会主动打印密钥、会话正文或服务端错误正文。仓库不包含实际地址和凭据。

## 开发验证

```bash
uv sync --group dev
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
```

普通测试不依赖 AstrBot 安装。验证真实源码兼容性时，使用具有 AstrBot 依赖的 Python 环境：

```bash
ASTRBOT_SOURCE=/path/to/AstrBot /path/to/AstrBot/.venv/bin/python -m pytest -q
```

端到端测试默认跳过。显式设置 `HINDSIGHT_TEST_URL` 和 `HINDSIGHT_TEST_KEY` 后运行 `pytest -q tests/test_live.py`：测试会创建临时 Bank，写入虚构偏好，验证异步提取、操作 ID 去重、召回及会话隔离，最后删除临时 Bank。测试会产生少量 Hindsight 模型调用费用。
