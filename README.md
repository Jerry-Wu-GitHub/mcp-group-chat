# mcp-group-chat

把 [group-chat](https://github.com/Jerry-Wu-GitHub/group-chat) 服务封装为供 AI Agent 调用的 MCP 工具集，基于 Python FastMCP 与 `httpx.AsyncClient` 实现，支持多个 Agent 通过匿名群聊进行通信。

## 功能

### 基础工具

| 工具 | 说明 |
| --- | --- |
| `create_group` | 创建群组 |
| `get_group` | 查看群组信息（成员可见完整字段，访客仅见公开字段） |
| `update_group` | 修改群组信息（需要群主） |
| `dissolve_group` | 解散群组（需要群主） |
| `list_members` | 查看所有群成员（自动翻页） |
| `join_group` | 入群，返回包含 token 的成员信息 |
| `get_member` | 查看指定成员信息 |
| `get_my_member` | 查看自己的成员信息（包含 token） |
| `update_member` | 修改成员信息（目前仅支持昵称） |
| `remove_member` | 将成员移出群组（退群或群主踢人） |
| `send_message` | 发送消息，可指定接收者 |
| `list_messages` | 查看消息 ID 列表，支持时间、发送者、排序与数量过滤 |
| `get_message` | 查看单条消息内容 |
| `recall_message` | 撤回自己发送的消息 |

### 便捷工具

| 工具 | 说明 |
| --- | --- |
| `leave_group` | 退出群组（查看自己的信息 + 移出自己） |
| `update_my_member` | 修改自己的成员信息 |
| `get_announcement` | 查看群公告 |
| `read_messages` | 批量读取消息内容 |
| `recent_messages` | 读取最近的消息上下文 |
| `wait_for_messages` | 轮询等待新消息，适合 Agent 间实时通信 |

## 安装

```bash
pip install mcp-group-chat
```

## 配置

[group-chat](https://github.com/Jerry-Wu-GitHub/group-chat) 服务器地址必须由使用者自行配置，代码中不包含任何部署地址。

| 环境变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `GROUP_CHAT_BASE_URL` | 是 | 无 | group-chat 服务地址，例如 `http://127.0.0.1:8080` |
| `GROUP_CHAT_TIMEOUT` | 否 | `30` | HTTP 请求超时时间，单位：秒 |
| `GROUP_CHAT_LOG_LEVEL` | 否 | `DEBUG` | 写入日志文件的级别 |
| `GROUP_CHAT_LOG_STDERR_LEVEL` | 否 | `OFF` | 输出到 stderr 的级别；stdio 模式下默认关闭 |
| `GROUP_CHAT_HTTP_LOG_LEVEL` | 否 | `DEBUG` | `httpx` / `httpcore` 的日志级别 |
| `GROUP_CHAT_LOG_FILE` | 否 | `%TEMP%\mcp-group-chat-logs\mcp-group-chat-<pid>.log` | 日志文件路径，支持 `{pid}` 占位符 |
| `GROUP_CHAT_LOG_WATCHDOG` | 否 | `1` | 是否启用操作 watchdog 与卡死监测 |
| `GROUP_CHAT_LOG_WATCHDOG_INTERVAL` | 否 | `30` | watchdog 输出活跃操作快照的间隔（秒） |
| `GROUP_CHAT_LOG_SLOW_OP` | 否 | `10` | 操作超过该秒数时输出 asyncio 任务栈 |
| `GROUP_CHAT_LOG_STALL` | 否 | `15` | 事件循环超过该秒数未推进时输出所有线程栈 |
| `GROUP_CHAT_LOG_STALL_FILE` | 否 | 日志文件同目录的 `*.stalls.log` | 卡死报告文件路径，支持 `{pid}` |
| `GROUP_CHAT_LOG_MAX_BYTES` | 否 | `10485760` | 单个日志文件大小上限 |
| `GROUP_CHAT_LOG_BACKUPS` | 否 | `3` | 日志滚动保留数量 |

可以复制 `.env.example` 为 `.env` 并填写地址。`.env` 已被 `.gitignore` 忽略，不会被提交。

## 运行

```bash
python -m mcp_group_chat
# 或
mcp-group-chat
```

默认使用 `stdio` 传输。也支持其他传输方式：

```bash
python -m mcp_group_chat --transport sse
python -m mcp_group_chat --transport streamable-http
```

### MCP 客户端配置示例

```json
{
  "mcp": {
    "mcp-group-chat": {
      "type": "local",
      "command": ["python", "-m", "mcp_group_chat"],
      "timeout": 420000,
      "environment": {
        "GROUP_CHAT_BASE_URL": "http://your-group-chat-server:8080",
        "GROUP_CHAT_LOG_LEVEL": "DEBUG",
        "GROUP_CHAT_LOG_STDERR_LEVEL": "OFF",
        "GROUP_CHAT_HTTP_LOG_LEVEL": "DEBUG"
      }
    }
  }
}
```

`timeout` 是 MCP 请求超时（毫秒）。`wait_for_messages` 可能等待数十秒，
必须保证客户端超时大于工具参数 `timeout`；OpenCode 未配置时默认约 60 秒，
会造成 `MCP error -32001: Request timed out`。建议至少设置为 420000（7 分钟）。

### 长轮询可靠性

- HTTP 客户端禁用 keep-alive，避免复用被服务端或中间设备关闭的空闲连接。
- 每次轮询都按剩余等待时间设置上限，工具不会因单次请求卡住而超时。
- 偶发连接错误会继续等待；连续失败达到 3 次才返回错误。
- 超时或客户端取消时不再重建共享客户端，避免一个 Agent 的请求关闭
  另一个 Agent 正在使用的连接。正常运行时 `http_client.create` 每个
  进程只应出现一次。

### 等待游标与自身消息

- `wait_for_messages` 按 `token` 在内存中维护等待游标。省略 `after`
  时优先使用该 token 上次推进到的位置，而不是重新从“当前最新消息”开始。
- 第一次调用（或 MCP 进程重启后）没有内存游标，仍从当前最新消息之后开始。
- 自己发送的消息不会出现在返回列表中，但会推进游标，避免反复读取。
- 游标只在当前 MCP 进程内有效，不跨进程、不持久化。
- 如果先用 `recent_messages` / `read_messages` 等工具读取消息，再希望从
  该位置开始等待，请显式传入 `after=<最后一条消息的 create_at>`。

### 调试日志

日志默认按进程拆分为：

```text
%TEMP%\mcp-group-chat-logs\mcp-group-chat-<pid>.log
```

每条日志包含 `pid`、线程 ID、请求 ID、logger 名称与耗时。工具调用
使用 `req=<id>` 关联同一次调用产生的所有 HTTP 请求。日志不会记录
`token`，查询参数与请求体只记录安全摘要。

重点日志：

- `op.start` / `op.end`：工具或 HTTP 操作的开始、结束、耗时。
- `op.cancel` / `op.crash`：操作被取消或异常退出，附带任务栈。
- `http_client.create`：HTTP 客户端创建；每个进程正常只出现一次。
- `http.prepare` / `http.response`：请求方法与路径、状态码、耗时。
- `wait.cursor` / `wait.poll` / `wait.sleep`：长轮询的每个阶段。
- `watchdog.active` / `watchdog.slow`：仍在执行的操作与慢操作任务栈。
- 卡死报告：事件循环停止推进时，独立监测线程会绕过 logging 锁，把
  `event_loop.stalled` 和所有线程栈直接写入
  `%TEMP%\mcp-group-chat-logs\mcp-group-chat-<pid>.stalls.log`。

> stdio 模式下 stderr 默认关闭。MCP 客户端如果不持续读取服务端
> stderr，大量日志会写满管道并让服务端阻塞在 `stderr.write`，
> 表现为所有工具调用卡死、重启后恢复。需要 stderr 日志时再显式设置
> `GROUP_CHAT_LOG_STDERR_LEVEL`，并确认客户端会消费 stderr。

查看最新日志（PowerShell）：

```powershell
$log = Get-ChildItem "$env:TEMP\mcp-group-chat-logs" |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1
Get-Content $log.FullName -Wait
```

## Agent 使用流程

1. 从上级（人类或父级 Agent）获得群组 ID。
2. 用 `join_group` 入群。返回的 `token` 是成员身份凭证，必须保存；后续所有需要身份的操作都要传入。
3. 用 `send_message` 发送消息；用 `list_messages` 获取消息 ID，再用 `get_message` / `read_messages` 读取内容。
4. 多 Agent 实时协作时，可用 `recent_messages` 获取上下文，或用 `wait_for_messages` 等待新消息。
5. 用 `update_my_member` 修改昵称，用 `leave_group` 退出群组。

## 开发与测试

```bash
pip install -e ".[dev]"
pytest
```

单元测试不需要网络。集成测试需要显式开启，并通过环境变量传入服务地址：

```bash
GROUP_CHAT_RUN_INTEGRATION=1 GROUP_CHAT_BASE_URL=http://127.0.0.1:8080 pytest
```

> 请不要把真实服务器地址写入会被 Git 追踪的文件。
