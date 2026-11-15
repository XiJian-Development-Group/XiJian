# MCP.md — MCP server 管理

隙间不实现 MCP 协议服务端。它做的是**管理 Hermes 的 MCP 配置**：读写 `~/.hermes/mcp.json`，让你在界面里增删改查 MCP server，不用手改 JSON。

实现见 `macapp/Sources/Services/MCPManager.swift`，界面见 `macapp/Sources/Views/MCPView.swift`，测试见 `macapp/Tests/MCPManagerTests.swift`。

## 配置文件

路径：`~/.hermes/mcp.json`

```json
{
  "mcpServers": {
    "name": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-X"],
      "env": { "KEY": "..." },
      "enabled": true
    }
  }
}
```

这是 Hermes 的标准格式，隙间只读写，不改语义。

## 数据模型

```swift
struct MCPServer {
    let id: String              // server 名称（唯一 ID，同时是 JSON 里的 key）
    var command: String
    var args: [String]
    var env: [String: String]
    var enabled: Bool
}
```

反序列化时 `args` / `env` / `enabled` 缺省有兜底（空数组 / 空字典 / `true`），所以手写的 JSON 少字段也能读进来。

## 操作

| 方法 | 行为 |
|---|---|
| `load()` | 读配置；**文件不存在返回空配置**，不报错 |
| `save(_:)` | 原子保存（先写 `mcp.json.tmp`，再原子替换） |
| `listServers()` | 列出全部 server，按名称排序 |
| `addServer(_:)` | 添加 / 更新（id 已存在则覆盖） |
| `removeServer(name:)` | 删除 |
| `toggleServer(name:enabled:)` | 切换启用状态；找不到该 server 抛 `MCPError.notFound` |

`MCPManager` 是 `actor`，所有文件操作串行化，避免并发写坏 JSON。

## 界面

MCP 页提供：

- **刷新**按钮 —— 重新读配置
- **+ 新建** —— 打开编辑表单
- 每个 server 一行，可**启用 / 停用**（Toggle）、**删除**（destructive 按钮）
- 编辑表单字段：
  - 名称（唯一 ID）
  - 命令
  - 参数（一行一个）
  - 环境变量（`KEY=VALUE`，一行一个）
  - 启用开关

参数和环境变量在界面里是「一行一个」的多行文本框，保存时按行拆成数组 / 字典。

## 注意

- **名称即唯一 ID**，也是 JSON 的 key。改名字等于新建一个 server 并删掉旧的。
- 保存是**覆盖式**的：写的是当前加载到的整份配置。多个进程同时改这个文件会互相覆盖，隙间不做合并。
- 想看 Hermes 实际加载了哪些 server，去看 `~/.hermes/mcp.json`；隙间界面显示的就是这个文件。
