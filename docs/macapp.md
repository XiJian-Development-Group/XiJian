# macapp.md — macOS 客户端详解

隙间的 macOS 客户端：**SwiftUI 界面 + 菜单栏常驻**，全 Swift，无 Python runtime，无内嵌子进程。

本文档描述当前代码的真实状态。工程结构总览见 [Dev.md](Dev.md)，功能完成情况见 [功能清单.md](功能清单.md)。

## 运行形态

- **菜单栏常驻**：`App.swift` 的 `AppDelegate.setupStatusItem()` 装状态项，点开弹主窗口。
- **主窗口**：`NavigationSplitView`，左侧栏 200–300pt，右侧详情区最小 600×500。
- **窗口关了 App 不退**：菜单栏图标还在，随时点开。

## 侧边栏页签

15 个页签，定义在 `AppViewModel.Tab`：

| 页签 | View | 做什么 |
|---|---|---|
| 状态 | StatusView | Hermes 安装 / 运行状态总览 |
| 终端 | TerminalView | 内嵌终端（PTY → Hermes CLI 子进程） |
| Dashboard | DashboardTabsView | Dashboard 子页管理（排序 / 启用禁用） |
| Workspace | WorkspaceSwitcherView | profile 切换（SOUL.md / MEMORY.md / USER.md） |
| 角色 | CharacterEditorView | 角色 / 人设编辑 |
| 记忆 | MemoryEditorView | 记忆文档编辑 |
| MCP | MCPView | MCP server 管理（详见 [MCP.md](MCP.md)） |
| Skills | SkillHubView | SkillHub 浏览与安装 |
| Tokens | TokenMonitorView | Token 用量监控 |
| 网络 | CNNetworkView | 国内网络加速 + 梯子代理 |
| 主题 | ThemeView | 主题切换 |
| 模型 | ModelView | 模型管理 |
| 高级 | SettingsAdvancedView | 高级设置 |
| 智能体 | AgentGroupView | Agent 群聊（多 profile 并行） |
| 运维 | HermesOpsView | 一键跑运维命令 |

`DashboardTabs` 允许用户对侧边栏 tab 排序和禁用，状态存在 `~/.hermes/dashboard-tabs.json`。

## 运维页（HermesOpsView）

每条命令一个按钮，跑完把输出摊开（可选中复制）：

| 按钮 | 命令 |
|---|---|
| 体检 | `hermes doctor` |
| 总状态 | `hermes status` |
| 定时任务 | `hermes cron list` |
| 定时任务体检 | `hermes cron doctor` |
| 会话 | `hermes sessions list` |
| 记忆状态 | `hermes memory status` |
| 技能 | `hermes skills list` |
| 升级 Hermes | `hermes update` |

命令全部经 `HermesCommandRunner` 执行，退出码非 0 时显示「退出码 %lld」。

## 核心 Service

### HermesInstaller

装 / 卸 / 备 / 更 Hermes。安装走 GitHub release 下载 + `ditto` 解压（`ditto -x -k`，不要用 `unzip`——`unzip` 会丢扩展属性，导致签名校验假报错）。

### HermesProcess + AppLifecycleManager

`AppLifecycleManager` 串起完整生命周期：

```
ensureHermesInstalledAndRunning()   安装检查 + 起进程
startGateway() / stopGateway() / restartGateway()
applyNetworkEnvironment()             注入网络环境变量给子进程
startDashboard()                      起 dashboard
```

### PTYTerminal + ANSIParser

内嵌终端：PTY → Hermes CLI 子进程，`ANSIParser` 解析输出转义序列。终端要点「连接」才启动。

### ProfileManager

管理多 workspace profile：读写 `SOUL.md` / `MEMORY.md` / `USER.md`。切换 profile 就是换这几个文件。

**profile 是 Hermes 的全局参数 `-p <名字>`，要放在子命令前面**：`hermes -p ops gateway run`。

### CNNetworkAdapter / CNNetworkPlan / CNMirrorCatalog

国内网络加速：逐个探测候选源（**串行**），选出可用的，安装与更新走镜像，并给 Hermes 子进程带上国内源的环境变量。

用户自己有梯子时，在网络页填代理地址，Hermes 子进程会带上 `HTTP_PROXY` / `HTTPS_PROXY`，本机地址不走代理；**改完要重启网关才生效**。

### MCPManager

读写 `~/.hermes/mcp.json`，详见 [MCP.md](MCP.md)。

### 其他

`SkillHubClient`（SkillHub）、`ModelManager`（模型）、`TokenMonitor`（Token 监控）、`WebSearchConfig`（Web Search 开关）、`AgentGroup`（Agent 群聊）、`KeychainStore`（钥匙串）、`AppPermissions`（权限）、`LogTailer`（日志跟踪）。

## 三语本地化

- 文案在 `Resources/Localizable.xcstrings`（zh-Hans / en / ja）。
- 取文案用 `loc("中文原文")`，没翻译时回落到原文。
- **String Catalog 必须同时进 `XiJianManagerKit` framework 的 bundle 和 App target**。`loc()` 读的是 `Bundle.xiJianManager`（框架自己的 bundle），只在 App target 里放一份的话，框架里的文案查找全部落空，三语就只剩中文原文。

## 已知坑

- **9119 是 dashboard 的端口，不是消息网关的**。消息网关不占 HTTP 端口。`hermes dashboard --status` 的输出里带着 `--port 9119`，从那儿解析实际端口，别写死。
- **gateway 端口不写死**：启动前先抢一个空端口，抢不到就报错退出，不拿 9119 兜底（带撞车的端口起来更糟）。
- `DarwinSocket.close(handle)` 里调 `close(handle)` 会被 Swift 解析成它自己，无限递归 + 栈溢出，测试进程直接崩。必须写 `Darwin.close(handle)`，方法名也别叫 `close`。
- 健康检查的测试别和 stop 任务并发——那样量到的是调度不是健康检查。stop 挪到断言之后。

## 构建运行

见 [Dev.md](Dev.md) 的「构建与运行」。
