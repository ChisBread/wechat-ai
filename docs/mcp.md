# MCP 使用指南

WeChat-AI 在 bot 同一进程内暴露 Streamable HTTP MCP Server。默认 Docker Compose 配置下：

- 宿主机 endpoint：`http://localhost:8100/mcp`
- 容器内 endpoint：`http://localhost:8000/mcp`
- 管理面板：`http://localhost:8100/dashboard`

MCP Server 能读取聊天记录并提交微信 RPA 动作，只适合作为内部服务使用。不要在没有反向代理鉴权、访问控制和审计的情况下暴露到公网。

默认安全策略：

- MCP endpoint 需要 `Authorization: Bearer <WECHAT_AI_MCP_TOKEN>`。
- 默认 `WECHAT_AI_MCP_TOKEN=wechat` 会被拒绝访问。
- 认证通过后，读取类 MCP 工具可用。
- `refresh_database`、`reset_wechat_window`、`set_message_polling` 默认被拦截，需要设置 `WECHAT_AI_MCP_ADMIN_ENABLED=true`。
- 发送消息、文件、拍一拍、群公告、退群、邀请/移除群成员、改群名等真实写操作默认被拦截，需要设置 `WECHAT_AI_MCP_WRITE_ENABLED=true`。
- 即使开启写操作，也建议 Agent 先用 `dry_run=true`，把目标、正文和群操作参数展示给人确认后再执行。

## 推荐 Agent 工作流

1. 调用 `get_runtime_status`，确认数据库、RPA、微信窗口可用。
2. 如果窗口状态异常，调用 `reset_wechat_window` 修正微信窗口尺寸和布局。
3. 调用 `search_contacts` 或 `get_contact_detail`，解析精确联系人或群聊。
4. 调用 `get_recent_messages`、`search_text_messages` 或 `get_chat_summary_context`，读取必要上下文。
5. 调用写操作前先设置 `dry_run=true`，只解析目标和参数。
6. 把解析到的目标、完整文本或群操作参数展示给人类确认。
7. 人类明确确认后，再调用对应写工具执行。

`leave_room`、`public_room_announcement`、`remove_room_member`、`invite_room_member`、`rename_room_name`、`rename_name_in_room` 这类群操作必须要求用户明确提出该操作，不能由 Agent 自行推断执行；确认后的真实执行调用必须传 `confirm=true`。

如果未开启对应环境变量，工具会返回 `status="blocked"`，这不是运行错误，而是安全开关生效。如果高风险群操作未传 `confirm=true`，会返回 `status="confirmation_required"`。

## 客户端接入

### 支持 Streamable HTTP 的客户端

直接配置：

```text
http://localhost:8100/mcp
```

请求头需要带：

```http
Authorization: Bearer <WECHAT_AI_MCP_TOKEN>
```

### Claude Code

Claude Code 可添加 HTTP MCP Server：

```bash
claude mcp add --transport http wechat-ai http://localhost:8100/mcp
```

推荐配套提示词见 [Claude Code 接入](clients/claude-code.md)。

### 只支持 stdio 的客户端

如果客户端只支持 stdio MCP，可以使用支持自定义 HTTP header 的 HTTP-to-stdio bridge，例如 `mcp-remote`。不同 bridge 的 header 参数不完全一致，核心要求是转发以下请求头：

```jsonc
{
  "mcpServers": {
    "wechat-ai": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "http://localhost:8100/mcp"
      ]
      // 需要按 bridge 文档附加请求头：
      // Authorization: Bearer ${WECHAT_AI_MCP_TOKEN}
    }
  }
}
```

本项目不内置该 bridge，请按你的客户端环境自行安装和维护。

### OpenClaw

OpenClaw 或类似支持 MCP JSON 配置的客户端可使用 Streamable HTTP：

```json
{
  "mcpServers": {
    "wechat-ai": {
      "transport": "streamable-http",
      "url": "http://localhost:8100/mcp",
      "headers": {
        "Authorization": "Bearer ${WECHAT_AI_MCP_TOKEN}"
      }
    }
  }
}
```

如果你的客户端字段名是 `type` 而不是 `transport`，保持 URL 不变，并按客户端文档选择 Streamable HTTP 类型。

## 工具列表

### 状态与身份

| 工具 | 用途 |
| --- | --- |
| `get_timestamp` | 当前 Unix 毫秒时间戳 |
| `get_runtime_status` | bot、RPA、数据库、队列、YOLO、dashboard 状态 |
| `get_wechat_user_info` | 当前微信身份信息，敏感字段脱敏 |
| `get_database_status` | 数据库发现、key、联系人、消息表状态 |
| `refresh_database` | 重新扫描数据库、key、联系人和消息表 |
| `get_wechat_window_status` | 微信窗口尺寸、布局和 YOLO/RPA 对齐状态 |
| `reset_wechat_window` | 将微信窗口恢复到 RPA/YOLO 期望尺寸 |
| `discover_dat_keys` | 自动发送图片 probe、定位 DAT、推断 XOR key 并派生/扫描 AES key |
| `set_message_polling` | 暂停或恢复数据库消息监听 |

### 联系人和会话

| 工具 | 用途 |
| --- | --- |
| `search_contacts` | 按微信 ID、备注、昵称、alias 模糊搜索联系人/群聊 |
| `get_contact_detail` | 解析单个联系人/群聊并返回详细状态 |
| `get_recent_chats` | 按最近消息时间列出有消息表的会话 |
| `query_room_member_list` | 从数据库读取群成员列表 |

### 消息读取

| 工具 | 用途 |
| --- | --- |
| `query_wechat_msg` | 按联系人、关键词、时间范围查询文本历史 |
| `search_text_messages` | 结构化查询文本历史，返回联系人、时间和消息列表 |
| `get_recent_messages` | 获取最近消息；`parse_media=true` 时尝试解析媒体路径，图片/视频会尽量返回 base64 |
| `get_recent_media_messages` | 获取最近图片、视频、文件等非文本消息，并尽量返回本地路径；图片/视频会尽量返回 base64 |
| `get_chat_summary_context` | 返回适合 LLM 上下文窗口的紧凑聊天行 |

### 已移植写操作

| 工具 | 用途 | 注意 |
| --- | --- | --- |
| `send_text_msg` | 文本消息入 RPA 队列并可等待执行结果 | 发送前先用 `dry_run=true` |
| `send_file_msg` | 发送容器内本地文件或 base64 上传的文件 | `file_path` 与 `file_base64` 二选一；上传解码后最大 10 MiB |
| `send_image_msg` | 接收 base64 图片并通过现有 RPA 文件动作按图片发送 | 无需预先上传文件；PNG/JPEG/WebP/GIF，解码后最大 10 MiB |
| `send_voice_msg` | 将本地音频或 base64 录入微信，发送原生语音条 | 最大 10 MiB、1–55 秒；本地 RPA、PulseAudio、FFmpeg |
| `get_rpa_result` | 按 `action_id` 查询原任务结果，不重新提交 | 用于 `queued` / `timeout` 后确认最终状态 |
| `send_pat_msg` | 对联系人或群成员执行“拍一拍” | 群内拍一拍要求目标头像在当前消息区可见 |
| `public_room_announcement` | 群公告入 RPA 队列 | 需要账号有群管理权限，真实执行需 `confirm=true` |
| `leave_room` | 退群操作入 RPA 队列 | 破坏性操作，真实执行需 `confirm=true` |
| `remove_room_member` | 移除群成员 | 破坏性操作，真实执行需 `confirm=true` |
| `invite_room_member` | 邀请联系人进群 | 需要当前账号有权限，真实执行需 `confirm=true` |
| `rename_room_name` | 修改群名 | 高影响操作，真实执行需 `confirm=true` |
| `rename_name_in_room` | 修改自己在群内的昵称 | 高影响操作，真实执行需 `confirm=true` |

这些写操作都依赖当前微信界面、窗口尺寸、OCR 和 YOLO 识别结果。调用前建议先确认 `get_wechat_window_status` 返回窗口已对齐；异常时先调用 `reset_wechat_window`。

## 参数协议

MCP 工具参数一律使用 `snake_case`，不要把 Web API、RPA action 或自然语言里的字段名混用进 MCP 调用。写操作前建议先调用 `dry_run=true`，根据返回的 `resolved`、`action_data` 和 `message_preview` 向人类展示确认内容。

不要向 MCP 写工具传 `target`、`content`、`is_chatroom`、`at_list` 这类内部字段；这些字段属于 RPA payload，不是 MCP 协议。MCP 会根据 `recipient_name` / `room_name` 解析联系人并自动判断是否群聊。

### 通用约定

| 字段 | 适用工具 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `dry_run` | 写操作 | `false` | `true` 时只解析目标和动作参数，不进入 RPA 队列，也不要求写开关。 |
| `wait_seconds` | RPA 写操作 | 文本 `12`，群改名类 `25`，其他 `12` | 等待本地 RPA 执行结果；`0` 表示只入队不等待。文本发送范围 `0-30` 秒，其他 RPA 动作范围 `0-60` 秒。 |
| `confirm` | 高影响群操作 | `false` | 退群、群公告、邀请/移除成员、改群名、改群昵称真实执行时必须传 `true`。 |
| `contact_name` / `recipient_name` / `room_name` | 联系人、消息和写操作 | 无 | 可以是微信 ID、群 ID、备注、昵称或显示名；Agent 应先用 `search_contacts` / `get_contact_detail` 解析。 |

### 状态与运维工具

| 工具 | 参数 |
| --- | --- |
| `get_timestamp` | 无 |
| `get_runtime_status` | 无 |
| `get_wechat_user_info` | 无 |
| `get_wechat_window_status` | 无 |
| `reset_wechat_window` | 无。需要 `WECHAT_AI_MCP_ADMIN_ENABLED=true`。 |
| `get_database_status` | 无 |
| `refresh_database` | 无。需要 `WECHAT_AI_MCP_ADMIN_ENABLED=true`。 |
| `set_message_polling` | `paused: bool`。`true` 暂停消息监听，`false` 恢复。需要 `WECHAT_AI_MCP_ADMIN_ENABLED=true`。 |
| `discover_dat_keys` | `send_probe: bool = true`，`scan_timeout_seconds: float = 120`。需要 admin；`send_probe=true` 时还需要 write。 |

### 联系人与消息读取工具

| 工具 | 参数 | 说明 |
| --- | --- | --- |
| `search_contacts` | `query: str`，`limit: int = 20`，`include_chatrooms: bool = true`，`include_contacts: bool = true` | `limit` 范围 `1-100`。 |
| `get_contact_detail` | `contact_name: str` | 返回联系人/群聊详情；群聊会尽量返回成员数量。 |
| `get_recent_chats` | `limit: int = 20` | `limit` 范围 `1-100`。 |
| `query_room_member_list` | `room_name: str` | 从数据库读取群成员列表，常用于群聊 @、拍一拍、移除成员前确认成员名。 |
| `get_recent_messages` | `contact_name: str`，`limit: int = 30`，`include_non_text: bool = true`，`parse_media: bool = false` | `limit` 范围 `1-200`；`parse_media=true` 时解析图片、视频、文件路径，图片/视频会尽量返回 `base64` 和 `base64_mime_type`。 |
| `search_text_messages` | `contact_name: str`，`query: str \| null = null`，`start_timestamp: int \| null = null`，`end_timestamp: int \| null = null`，`limit: int = 100` | 时间戳为 Unix 秒；`limit` 范围 `1-500`。 |
| `get_recent_media_messages` | `contact_name: str`，`limit: int = 20` | 只返回最近非文本消息，`limit` 范围 `1-100`。 |
| `get_chat_summary_context` | `contact_name: str`，`limit: int = 40` | 返回适合放进 LLM 上下文的紧凑文本，`limit` 范围 `1-120`。 |
| `query_wechat_msg` | `contact_name: str`，`query: str \| null = null`，`start_timestamp: int \| null = null`，`end_timestamp: int \| null = null`，`limit: int = 500` | 兼容旧版文本查询工具，新接入优先用 `search_text_messages`。 |

### 写操作工具

| 工具 | 参数 | 说明 |
| --- | --- | --- |
| `send_text_msg` | `recipient_name: str`，`message: str`，`at_user_name: str \| null = null`，`quote_message: str \| null = null`，`dry_run: bool = false`，`wait_seconds: float = 12` | 给联系人或群聊发文本。群聊 @ 使用 `at_user_name`，引用某条消息用 `quote_message`（当前聊天窗口里的消息正文）；不要把 `@成员名` 手写进 `message`。 |
| `send_file_msg` | `recipient_name: str`，`file_path: str \| null = null`，`dry_run: bool = false`，`wait_seconds: float \| null = 12`，`file_base64: str \| null = null`，`file_name: str \| null = null` | `file_path` 与 `file_base64` 必须且只能提供一种。路径须在容器内可读；上传支持裸 base64 或 Data URI，解码后最大 10 MiB。 |
| `send_voice_msg` | `recipient_name: str`，`file_path: str \| null = null`，`audio_base64: str \| null = null`，`dry_run: bool = false`，`wait_seconds: float \| null = 12` | 两种音频输入必须且只能提供一种。发送原生语音条；不支持 @，不包含 TTS。 |
| `send_image_msg` | `recipient_name: str`，`image_base64: str`，`mime_type: str \| null = "image/png"`，`file_name: str \| null = null`，`dry_run: bool = false`，`wait_seconds: float \| null = 12` | 支持裸 base64 或 `data:image/png;base64,` 前缀；真实格式以文件头为准，MIME 与扩展名自动纠正。不支持 `at_user_name`。 |
| `send_pat_msg` | `user_name: str`，`room_name: str \| null = null`，`dry_run: bool = false`，`wait_seconds: float = 12` | 私聊拍一拍只传 `user_name`；群聊拍一拍传 `room_name` 和群内成员 `user_name`。 |
| `public_room_announcement` | `room_name: str`，`content: str`，`force_edit: bool = false`，`confirm: bool = false` | 发布或编辑群公告；真实执行必须 `confirm=true`。 |
| `leave_room` | `room_name: str`，`confirm: bool = false` | 退群；真实执行必须 `confirm=true`。 |
| `remove_room_member` | `room_name: str`，`member_name: str`，`dry_run: bool = false`，`wait_seconds: float = 12`，`confirm: bool = false` | 移除群成员；真实执行必须 `confirm=true`。 |
| `invite_room_member` | `room_name: str`，`user_name: str`，`dry_run: bool = false`，`wait_seconds: float = 12`，`confirm: bool = false` | 邀请联系人进群；真实执行必须 `confirm=true`。 |
| `rename_room_name` | `room_name: str`，`new_name: str`，`dry_run: bool = false`，`wait_seconds: float = 25`，`confirm: bool = false` | 修改群名；真实执行必须 `confirm=true`。 |
| `rename_name_in_room` | `room_name: str`，`new_name_in_room: str`，`dry_run: bool = false`，`wait_seconds: float = 25`，`confirm: bool = false` | 修改当前账号在群里的昵称；真实执行必须 `confirm=true`。 |

### 文件上传与发送

`send_file_msg` 保留 `file_path` 方式，同时支持直接传 `file_base64`，两者必须且只能提供一种。上传无需预先访问容器文件系统，例如：

```json
{
  "tool": "send_file_msg",
  "arguments": {
    "recipient_name": "文件传输助手",
    "file_base64": "aGVsbG8K",
    "file_name": "hello.txt",
    "dry_run": true
  }
}
```

- 支持标准裸 base64 和 `data:application/pdf;base64,...` 等 Data URI（包括 `data:text/plain;charset=utf-8;base64,...`）。不接受中间换行或 URL-safe base64；解码后必须非空，最大 **10 MiB（10,485,760 字节）**，不限文件格式。此限制只针对上传，不改变本地路径发送。
- `file_name` 默认为 `file.bin`。自动去掉目录部分（包括 Windows 路径）、不可打印字符及首尾空格和点，保留文件扩展名；清理后为空则使用默认名，超过 255 UTF-8 字节则拒绝。微信读取的暂存文件使用清理后的文件名；响应 `file` 字段包含 `file_name` 与 `bytes`，不回显 base64。
- `dry_run=true` 只解码校验并解析目标，不落盘、不入队，无需开启写开关。真实发送需要 `WECHAT_AI_MCP_WRITE_ENABLED=true` 和本地 RPA 队列。
- 上传文件暂存于 `wechat_ai_send_files_*` 系统临时目录，入队前失败立即清理；入队后在执行结束时清理，包括失败和异常。`queued` / `timeout` 时文件会保留到执行结束，请通过 `get_rpa_result(action_id)` 查询，不要自动重发。

### 图片上传与发送

调用端持有图片 bytes 时，先编码为 base64 字符串，再调用 `send_image_msg`，无需访问容器文件系统。工具复用 `SendFileAction`，微信会按图片渲染；收件人和群聊使用与 `send_file_msg` 相同的解析规则。

下面用一张很小的 PNG 演示裸 base64 和 dry run。此调用只校验图片并解析目标，不落盘、不入队，也不要求开启写开关：

```json
{
  "tool": "send_image_msg",
  "arguments": {
    "recipient_name": "测试群",
    "image_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYPgPAAEDAQAIicLsAAAAAElFTkSuQmCC",
    "mime_type": "image/png",
    "file_name": "example.png",
    "dry_run": true
  }
}
```

确认目标后，开启 `WECHAT_AI_MCP_WRITE_ENABLED=true` 并发送。也可以传 data URI：

```json
{
  "tool": "send_image_msg",
  "arguments": {
    "recipient_name": "测试群",
    "image_base64": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYPgPAAEDAQAIicLsAAAAAElFTkSuQmCC",
    "file_name": "example.png",
    "wait_seconds": 12
  }
}
```

- 图片解码后必须非空，最大 **10 MiB（10,485,760 字节）**。只接受标准 base64（不接受中间换行或 URL-safe base64），支持 PNG/JPEG/WebP/GIF 文件头；空数据、非法编码、超限和不支持的格式返回 JSON `status=invalid_request`。必填参数缺失会由 MCP 参数校验拒绝。
- `mime_type`、data URI 的 MIME 和 `file_name` 后缀仅作为提示，实际 MIME 和扩展名以图片文件头为准。不会缩放或转码上传内容；文件头校验不保证损坏的图片能被微信解码。
- 返回 JSON 包含 `recipient_name`、`resolved`、`image: {mime_type, bytes, file_name}`、`dry_run`、`queued`、`completed`、`result` 和 `wait_seconds`。`image.file_name` 是去掉路径并纠正扩展名后的展示名称；磁盘文件名使用 UUID，不使用调用端提供的路径。
- 真实发送要求本地 RPA 队列，无法访问本地临时文件的远程 dispatcher 返回 `unavailable`。未开启写开关返回 `blocked`。
- `wait_seconds` 默认 12 秒，范围为 0–60 秒；`null` 使用默认值，`0` 只入队。`queued` 或 `timeout` 均不代表已发送，也不会取消队列任务；用返回的 `action_id` 调用 `get_rpa_result` 查询原任务，禁止自动重发。`executed` 且 `completed=true`、`result.ok=true`、`result.verified=true` 表示已在目标会话的数据库中确认新外发消息，不是对方已读回执。

文本、图片和文件的所有 RPA 入口（MCP、Dashboard、MQTT、插件队列）统一进行发送核验：发送前记录会话消息基线，点击发送后最多轮询数据库 10 秒，要求当前账号发出的新增消息具备服务器 ID，文本完整匹配或媒体 MD5 匹配。旧消息、他人消息、仅有本地 ID 的待发送记录都不能作为成功依据。数据库不可用或目标无法唯一解析时不执行发送；发送后超时、读取失败或内容无法匹配时返回 `failed`、错误原因及 `retryable=false`。微信转码导致媒体哈希不同也会保守返回 `failed`，需人工查看最近消息，不能据此自动重发。

`get_rpa_result(action_id)` 返回 `queued`、`running`、`executed`、`failed` 或 `unknown`。结果仅在内存保留最近 1000 个任务，进程重启或结果过期后为 `unknown`；此时也应先查最近消息，不能把结果缺失当作未发送。
- 图片暂存于系统临时目录下的 `wechat_ai_send_images_*` 目录。入队前失败立即清理；入队后由 RPA 执行结束的 `finally` 清理，包括执行失败和异常。等待超时也会保留文件直到执行结束，避免微信读取时文件已被删除。

### 语音发送

使用微信原生录音功能，将已准备好的音频通过独立虚拟麦克风播放给微信。支持 FFmpeg 可解码的 WAV、MP3、M4A、OGG、FLAC 等音频；内容在容器内处理，不调用第三方语音服务。需要文字转语音时，先由调用方生成音频。

```json
{
  "tool": "send_voice_msg",
  "arguments": {
    "recipient_name": "文件传输助手",
    "file_path": "/config/exports/reply.wav",
    "dry_run": true
  }
}
```

调用方也可以用 `audio_base64` 代替 `file_path`，传标准 base64 或 `data:audio/wav;base64,...`。`dry_run=true` 会实际解码到临时目录以验证音频，并在返回前删除；不操作微信、不创建麦克风、不入队。确认目标和音频后去掉 `dry_run`，真实执行需要 `WECHAT_AI_MCP_WRITE_ENABLED=true`。

- 输入最多 10 MiB，解码后时长必须为 **1–55 秒**；超过上限直接拒绝，不截断，也不自动拆分发送。预留时间用于录音启动与结束，避免微信 60 秒录音上限。FFmpeg 解码超时为 20 秒，不接受网络 URL。
- `recipient_name` 只接受精确的微信 `username`，或唯一精确匹配的联系人/群名称；不会采用模糊搜索结果入队。文件传输助手的中英文正式标题都指向 `filehelper`；有其他联系人同名时拒绝入队。
- 只在微信主窗口处于前台时切换会话。实时聊天标题已精确匹配且在联系人中唯一指向目标账号时跳过切换，否则在切换后重新识别；开录前和发送前均复核前台、实时标题和账号映射。不使用搜索结果或会话缓存判定。文件传输助手接受中英文正式标题；群人数后缀不影响精确匹配，但存在同名歧义时仍拒绝发送。
- 需要 Linux 微信 **4.1.13 浅色界面、100% DPI**。会匹配“发语音 / 取消 / 发送”实际图标；主题、缩放或新版界面不匹配时返回失败，不盲点坐标。执行期间不要手动切换聊天或操作录音界面。
- 需要本地 RPA 队列及 `ffmpeg`、`pactl`、`paplay`。新镜像已包含依赖和 `PULSE_SERVER=unix:/defaults/native`；升级请重建容器。微信与 bot 必须访问同一个 PulseAudio 服务。微信提示“未检测到麦克风设备”时检查该连接和 `/defaults` 目录的可遍历权限。
- 每次发送创建独立音频设备，录音期间临时切换默认输入，验证并绑定新建的微信录音流。微信已有录音或通话时拒绝执行。结束后恢复原默认输入并卸载临时设备；录音失败时尝试取消，不降级成文件附件。如果微信已失去焦点，不会盲点取消或按 Esc，此时需检查微信确认录音状态，禁止自动重发。不要同时让其他应用开启录音。
- 容器会在微信启动前创建常驻输入设备 `wechat_ai_input`，供微信枚举麦克风；它映射 Selkies 的 `input.monitor`，与每次发送的临时设备分开。旧容器首次升级需重启微信，避免微信缓存“无麦克风”的状态。
- 播放耗时接近音频时长。`wait_seconds` 范围 0–60，默认 12；长语音可能先返回 `timeout`。这不会取消发送，也不会提前删除音频；请通过 `get_rpa_result(action_id)` 查询原任务，禁止自动重发。暂存音频由任务结束时清理。
- 成功需要在目标会话的数据库中找到唯一的新增外发语音，发送者为当前账号、有服务器 ID，时长与本次录音相差不超过 2 秒。返回 `verification=database_voice_metadata`、`audio_content_verified=false`：微信重新编码了录音，因此没有核验音频内容相同，也不表示对方已播放。记录不匹配、匹配多条或数据库不可用都不会报告成功。

### 语音转写

在 `config/config.yaml` 中配置并重启 bot：

```yaml
voice_transcription:
  enabled: true
  timeout: 20
```

默认关闭。启用后，只处理数据库监听收到的新入站语音；已有文字和自己的语音
直接沿用原流程。未转写的语音进入现有 RPA 队列，核对会话标题后对可见的最近
入站语音调用“转文字”，按账号/会话/消息 ID 去重，并回查原消息的
`packed_info_data.info.audioTxt`（兼容 XML 的 `voicetrans.transtext`）。
仅当数据库出现文字时判定成功，不使用 OCR 文字作为语音转写结果。
Linux 微信 4.1.13 可能在显示文字后仍未落库，因此触发后会短暂切换到自己的会话，
再返回目标会话促使客户端保存；该过程不发送消息。

菜单匹配会移除符号和空格，允许完整标签前最多两个 OCR 图标字符（例如 `图语音转文字`、
`图收藏`），同时校验菜单项位于“收藏”上方且左对齐；不匹配残缺文字或“收起文字”。
菜单识别失败会记录有长度限制的 OCR 标签列表，便于排查。

转写完成后才向插件交付这条语音；首次失败自动排到 RPA 队列末尾重试一次，
重试仍失败或重试入队失败时，只向插件交付一次原消息，不无限重试。其他消息监听不阻塞，
但后续文本可能先于语音交付。`timeout` 是每次尝试进入识别阶段后的等待预算，限制为
1–30 秒，不含排队、切换会话和单次 OCR 的耗时。每次最多检查 8 条可见入站语音；
同一会话中邻近语音也可能被转写。旧历史不自动回补，界面不可见或菜单不支持时失败。
微信识别可能依赖联网，本功能不提供离线 ASR。

`get_recent_messages` 和 `get_chat_summary_context` 可直接读取已有转写，不触发界面操作，
无需 `parse_media=true`。语音结果包含 `voice_to_text`，`text` 为 `【语音】...`。
启用自动转写时，MCP / Dashboard 的消息列表、媒体列表、会话预览和摘要上下文
仅展示已有非空转写文字的入站语音；检查直接依据数据库内容，因此监听尚未入队、
排队、转写中、失败或超时都不会提前暴露空语音。文字落库后，下次查询按原消息 ID
和原时间顺序显示，不新增重复记录。此规则也会隐藏尚无文字的旧入站语音，但不会
自动回补历史；自己的语音和关闭自动转写时保持原行为。列表最多额外读取 64 条
候选记录补足被隐藏的位置，仍可能少于请求数量。插件失败回退行为不变。

Dashboard 状态中的 `services.voice_transcription` 提供开关、等待数、已完成缓存数，以及进程启动以来的重试数 `retried` 和最终失败数 `failed`。
最终失败的语音仍遵循上述隐藏规则，可在日志和状态中排查并手动重试；不向桥发送失败占位。

需要重试指定历史消息时，可通过已认证的 Dashboard RPA 接口提交
`action_type: "transcribe_voice"`，`action_data` 包含 `target`（会话显示名）、
`target_username`、`server_id` 和 `message_db_path`。这仍受上述可见范围限制。

### 群聊 @ 协议

群聊 @ 必须通过 `send_text_msg.at_user_name` 表达，`message` 只放真正要发送的正文。若回复要指向被回复的那条消息，也可以用 `quote_message` 改为引用回复，两种方式二选一。比如用户要求“在测试群 @Bread 发送 机器人测试”，调用应写成：

```json
{
  "tool": "send_text_msg",
  "arguments": {
    "recipient_name": "测试群",
    "message": "机器人测试",
    "at_user_name": "Bread",
    "dry_run": true
  }
}
```

确认后再去掉 `dry_run`：

```json
{
  "tool": "send_text_msg",
  "arguments": {
    "recipient_name": "测试群",
    "message": "机器人测试",
    "at_user_name": "Bread",
    "wait_seconds": 20
  }
}
```

注意：

- 不要把正文写成 `@Bread 机器人测试`，否则 RPA 会把 `@` 当作普通输入或造成重复 @。
- `at_user_name` 传群成员在微信里可搜索/可显示的名字，例如备注、群昵称或昵称。成员名不确定时，先调用 `query_room_member_list`。
- RPA 只点击新出现且完整昵称精确匹配的唯一可见候选（包含向聊天区左侧伸出的弹窗，短昵称漏检时裁出变化区域放大识别），并在发送正文前复制输入框内容核对完整 `@昵称` 及分隔符。候选不明确、OCR/点击失败或结果不符时，会清空草稿并返回失败，不会退回按 Enter 选择首项或继续发送。昵称中的空格和大小写会保留，兼容微信 @ 芯片复制时带有的前置 U+2005 分隔符。失败时直接聚焦编辑区清空草稿，不使用可能隐藏主窗口的 Escape。
- 文本发送前会回读完整草稿确认粘贴结果；文本和文件发送都要求发送按钮已呈绿色可用状态，才会点击按钮的实际位置。
- 当前 MCP 协议一次只接受一个 `at_user_name`；需要多人 @ 时，应先确认前端 RPA 支持情况，避免自行拼接多个 `@`。

### 引用回复

`send_text_msg.quote_message` 把回复变成微信「引用消息」：传入当前聊天窗口里要引用的消息正文（通常就是被回复的问题），RPA 会在聊天区按文本找到最新的匹配气泡，右键选择「引用」，再粘贴正文发送。找不到气泡或菜单点选失败时，正文仍按普通文本发出，不会丢回复；响应的 `result.quoted` 表示是否真的带上了引用。

```json
{
  "tool": "send_text_msg",
  "arguments": {
    "recipient_name": "测试群",
    "message": "按征求意见稿，机上查验看 CCC 标识和额定能量。",
    "quote_message": "@Nemu senior vice president 是什么",
    "wait_seconds": 20
  }
}
```

注意：

- 引用条属于草稿但不参与编辑器文本复制，所以带引用发送时只校验正文本身。
- 引用消息在数据库里是 appmsg，正文不经 `chat_message_text` 解码；发送核验接受“发送后新增的本人引用消息”作为落地证据。
- 引用与 @ 是两种指代方式，同一条消息不要同时传 `quote_message` 和 `at_user_name`。

### 群聊 @ 解析

`get_recent_messages` 等消息接口会解析群聊文本里的 @：`at` 是 `[{username, name}]`，`at_usernames` 是解析出的 username 列表，`at_all` 表示 `@所有人`；解析结果包含当前登录账号时附带 `mentions_self: true`。解析依赖群成员显示名（群昵称、备注、昵称均可），成员改名后索引最多缓存 60 秒。

### 返回状态

工具返回 JSON 字符串。Agent 不应只看 HTTP 成功，而要检查 JSON 里的 `status`：

| `status` | 含义 | Agent 处理方式 |
| --- | --- | --- |
| `ok` | 读取或运维工具成功。 | 可以使用返回数据继续任务。 |
| `dry_run` | 写操作只完成目标解析，没有执行。 | 展示 `resolved`、`action_data`、`message_preview` 给人确认。 |
| `queued` / `running` | 动作已进入队列或正在执行，尚未确认完成。 | 按 `action_id` 查询 `get_rpa_result`，不要重新提交。 |
| `executed` | RPA 返回完成，并且 `result.ok=true`；文本/图片/文件还必须通过数据库核验。 | 可以说明操作已执行。 |
| `failed` | RPA 执行或发送核验失败。 | 展示 `result.error` 和 `guidance`；不要自动重发，未确认消息可能稍后出现。 |
| `timeout` | 动作已提交，但等待超时。 | 查询 `get_rpa_result(action_id)`，不要重新发送。 |
| `blocked` | MCP 安全开关未开启。 | 提示用户检查 `WECHAT_AI_MCP_ADMIN_ENABLED` 或 `WECHAT_AI_MCP_WRITE_ENABLED`。 |
| `confirmation_required` | 高影响操作缺少 `confirm=true`。 | 先向人类确认，确认后再带 `confirm=true` 调用。 |
| `invalid_request` | 参数缺失或不合法。 | 修正参数名、路径、目标名后重试。 |
| `not_found` | 未找到联系人、群聊或成员。 | 先用搜索工具重新解析目标。 |
| `unavailable` / `error` | 运行时、数据库、窗口或工具异常。 | 停止写操作，报告阻塞原因。 |

## Dashboard 与 MCP 暴露建议

Dashboard 地址是 `http://localhost:8100/dashboard`，内置 Basic Auth。账号密码来自 `WECHAT_AI_DASHBOARD_USERNAME` / `WECHAT_AI_DASHBOARD_PASSWORD`，默认 `wechat/wechat` 会被拒绝登录。Dashboard 状态变更 POST 还要求 `X-WeChat-AI-Dashboard: 1`，页面会自动携带；脚本调用时需要手动加。MCP 地址是 `http://localhost:8100/mcp`，需要 Bearer token，默认 `WECHAT_AI_MCP_TOKEN=wechat` 会被拒绝。

MCP 本身面向可信 Agent 客户端。把 `8100` 端口暴露到其他机器前，请至少满足以下条件：

- 使用 HTTPS 反向代理或 VPN，不裸露明文公网访问。
- 反向代理层增加登录鉴权、IP 白名单或内网访问控制。
- 只在确实需要时开启 `WECHAT_AI_MCP_ADMIN_ENABLED` 和 `WECHAT_AI_MCP_WRITE_ENABLED`。
- 不把 `.env`、`config/`、`xwechat_files/` 和容器内 `/config` 目录同步到不可信位置。

## 媒体与图片 DAT

`get_recent_messages(parse_media=true)` 和 `get_recent_media_messages` 会尽量返回图片、视频、文件的本地路径；图片/视频会尽量额外返回 `base64` 和 `base64_mime_type`。Dashboard 的 `/dashboard/media?path=...` 只代理允许目录内的本地文件。

Linux 微信 4.x 图片通常是加密 `.dat`：

- 已配置 `aes_xor_key` 时，Dashboard 会尝试解密后以内联 PNG/JPEG/GIF 返回。
- 未配置 DAT AES key 时，媒体接口返回 JSON 诊断，包含 DAT 版本、分段大小、是否缺 key 等信息；这表示路径解析成功，但图片内容还不能显示。
- `aes_xor_key` 写在 `config.yaml` 顶层，格式为 `AES文本key,60` 或 `hex:<hexkey>,60`。
- Dashboard 顶部“发现图片密钥”和 MCP `discover_dat_keys` 会自动生成 probe 图片并发送到文件传输助手，然后定位 `_h.dat`、推断 XOR key，并优先用 Linux 微信的 `kvcomm/key_<code>_*.statistic` 与账号目录派生 AES key；派生失败时再扫描 WeChat 进程内存候选。该工具需要 `WECHAT_AI_MCP_ADMIN_ENABLED=true`；如果 `send_probe=true`，还需要 `WECHAT_AI_MCP_WRITE_ENABLED=true`。
- 发现成功后会写回 `config.yaml` 顶层 `aes_xor_key`。后续 Dashboard 正常复用持久化 key；如果媒体解密失败，会先基于当前 DAT 和本地 `kvcomm` 做一次不发送消息的轻量刷新，仍失败时才需要重新触发完整 probe 流程。

## 示例

搜索联系人：

```json
{
  "tool": "search_contacts",
  "arguments": {
    "query": "张三",
    "limit": 5
  }
}
```

准备发送但不真正发送：

```json
{
  "tool": "send_text_msg",
  "arguments": {
    "recipient_name": "张三",
    "message": "我稍后回复你。",
    "dry_run": true
  }
}
```

人工确认后发送：

```json
{
  "tool": "send_text_msg",
  "arguments": {
    "recipient_name": "张三",
    "message": "我稍后回复你。",
    "wait_seconds": 12
  }
}
```

群聊 @：

```json
{
  "tool": "send_text_msg",
  "arguments": {
    "recipient_name": "测试群",
    "message": "机器人测试",
    "at_user_name": "Bread",
    "dry_run": true
  }
}
```

重置微信窗口尺寸：

```json
{
  "tool": "reset_wechat_window",
  "arguments": {}
}
```

查询媒体消息：

```json
{
  "tool": "get_recent_media_messages",
  "arguments": {
    "contact_name": "文件传输助手",
    "limit": 10
  }
}
```
