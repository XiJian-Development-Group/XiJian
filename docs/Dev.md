# Dev.md — 工程结构总览

隙间（XiJian Manager）是 **Hermes Agent 的 macOS 桌面管理器**。全 Swift 实现，单 macOS 平台。

本文档描述**当前代码的真实结构**。开发流水和历史决策在 `notes.md`，功能的完成情况在 `功能清单.md`。

## 平台与工具链

| 项 | 值 |
|---|---|
| 最低系统 | macOS 26.0 |
| Swift | 5.9（Xcode 27） |
| 界面 | SwiftUI |
| 构建 | XcodeGen（`macapp/project.yml` → 生成 `.xcodeproj`） |
| 依赖 | SPM：swift-markdown-ui、NetworkImage、cmark-gfm |
| 测试 | XCTest（19 个测试文件，单元测试 target） |

## 目录树

```
XiJian/
├── macapp/                          # 全部代码在这里
│   ├── project.yml                  # XcodeGen 工程定义（唯一事实来源）
│   ├── XiJianManager.xcodeproj      # 生成物，勿手改
│   ├── Configs/
│   │   ├── Debug.xcconfig           # -Onone + incremental
│   │   └── Release.xcconfig         # wholemodule + -O
│   ├── Entitlements.entitlements
│   ├── Resources/
│   │   ├── Assets.xcassets          # AppIcon / AccentColor
│   │   ├── Localizable.xcstrings    # 三语文案（zh-Hans / en / ja）
│   │   └── icon.png
│   ├── Sources/
│   │   ├── App.swift                # @main + AppDelegate（菜单栏）
│   │   ├── BundleSupport.swift      # 框架 bundle 定位
│   │   ├── Localization.swift       # loc() 取文案
│   │   ├── Models/                  # 数据模型
│   │   ├── Services/                # 业务逻辑（对 Hermes 的所有实际操作）
│   │   ├── Theme/                   # AppTheme / DesignSystem
│   │   ├── ViewModels/
│   │   └── Views/                   # SwiftUI 界面
│   └── Tests/                       # 19 个 XCTest 文件
├── docs/                            # 文档（本目录，见 docs/README.md 地图）
├── .hermes/plans/                   # 开发计划
├── archive/                         # 已归档内容的说明（见 archive/README）
└── build.sh                         # 顶层构建脚本
```

## 构建与运行

```bash
cd macapp
xcodegen generate
xcodebuild -project XiJianManager.xcodeproj -scheme XiJianManager -configuration Debug build
open build/Debug/XiJianManager.app
```

跑测试：

```bash
xcodebuild -project XiJianManager.xcodeproj -scheme XiJianManager test
```

## target 分层（重要）

工程有三个 target，这个拆分有实际原因，别合并：

| target | 类型 | 说明 |
|---|---|---|
| `XiJianManagerKit` | framework | 全部业务代码（除 `App.swift`）。**String Catalog 必须同时进这个 framework 的 bundle** —— `loc()` 读的是 `Bundle.xiJianManager`（框架自己的 bundle），只在 App target 里放一份的话，框架里的文案查找全部落空，三语只剩中文原文。 |
| `XiJianManager` | application | 只有 `App.swift`（`@main`） |
| `XiJianManagerTests` | unit-test | 依赖 `XiJianManagerKit` |

Bundle ID：

- App：`com.skyc8266.xi-jian-manager-dev`
- Framework：`com.skyc8266.xi-jian-manager.kit`

## 架构分层

```
View (SwiftUI)
  ↓ 调 Service
Service (actor / class)     ← 真正干活的地方：跑命令、读写文件、管进程
  ↓
Model (struct / Codable)    ← 纯数据
```

**Service 是唯一允许碰 Hermes 的地方**。View 不直接跑 shell、不直接读 `~/.hermes/`。这样命令表、文件路径、错误处理只有一处定义。

主要 Service：

| Service | 职责 |
|---|---|
| `HermesInstaller` | 装 / 卸 / 备 / 更 Hermes（GitHub release 下载 + `ditto` 解压） |
| `HermesProcess` | gateway 进程管理（启 / 停 / 重启 / 健康检查） |
| `AppLifecycleManager` | 串起安装 → 起进程 → 注入网络环境 → 起 dashboard |
| `HermesCommandRunner` | 统一的命令执行器 + 命令表（见下） |
| `PTYTerminal` | 内嵌终端（PTY → Hermes CLI 子进程） |
| `ANSIParser` | 解析终端 ANSI 输出 |
| `ProfileManager` | profile 切换（读写 SOUL.md / MEMORY.md / USER.md） |
| `MemoryDocument` / `SoulDocument` | 人设与记忆文档的读写模型 |
| `MCPManager` | 读写 `~/.hermes/mcp.json`（详见 MCP.md） |
| `SkillHubClient` | SkillHub 浏览与安装 |
| `ModelManager` | 模型管理 |
| `TokenMonitor` | Token 用量监控 |
| `WebSearchConfig` | Web Search 开关与配置 |
| `CNNetworkAdapter` / `CNNetworkPlan` / `CNMirrorCatalog` | 国内网络加速（探测 / 选源 / 安装） |
| `AgentGroup` | Agent 群聊（多 profile 并行） |
| `DashboardTabs` | Dashboard 子页管理 |
| `AppPermissions` | 权限申请 |
| `KeychainStore` | 钥匙串存取 |
| `LogTailer` / `LogEntry` | 日志跟踪 |

## Hermes 命令表

命令表在 `HermesCommandRunner.Command` 里，**对着 `hermes --help` 写**，不是猜的。改命令前先跑 `hermes --help` 核对。

```
gateway run / start / stop / restart / status / list
doctor / status
cron list / cron doctor
sessions list
memory status
skills list / skills install
update
chat
dashboard
```

两个容易踩的点：

- **profile 是全局参数 `-p <名字>`，得放在子命令前面**：`hermes -p ops gateway run`，不是 `hermes gateway run -p ops`。
- **9119 是 dashboard 的端口，不是消息网关的**。消息网关（QQ／微信／钉钉）根本不占 HTTP 端口。dashboard 用 `hermes dashboard --port N --host 127.0.0.1 --no-open`，端口不用猜——`hermes dashboard --status` 的输出里带着 `--port 9119`，解析出来就是已经在跑的那个。

## 国内网络加速

```
CNMirrorCatalog   候选源清单（每条带探测地址）
CNNetworkAdapter  逐个探测、选出能用的
CNNetworkPlan     安装与更新走镜像；给 Hermes 子进程带上国内源环境变量
```

探测要**串行**做，并发会产生假阳性和假阴性。用户自己有梯子时，在 `CNNetworkView` 里填代理地址，Hermes 子进程会带上 `HTTP_PROXY` / `HTTPS_PROXY`，本机地址不走代理；改完要重启网关才生效。

判定候选源可用不能只看「能访问」——要确认它**拥有目标软件所需的全部包**。Git 源必须 `ls-remote` 真拿到 refs；只探索引根路径会得到假阳性。
