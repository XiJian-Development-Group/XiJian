# 隙间 · XiJian Manager

Hermes Agent 的 macOS 桌面管理器。全 Swift 实现，单 macOS 平台。

| 项目 | 说明 |
|------|------|
| **名称** | 隙间 (XiJian Manager) |
| **类型** | Hermes Agent 桌面 GUI |
| **语言** | 简体中文 / English / 日本語 |
| **代码仓库** | [github.com/XiJian-Development-Group/XiJian](https://github.com/XiJian-Development-Group/XiJian) |
| **目标平台** | macOS 26.0+ (Apple Silicon) |

## 是什么

隙间是 Hermes Agent 的桌面前端：把 Hermes 那些需要改配置文件或命令行的操作（安装 / 启停 / 切换人设 / 管理记忆 / MCP / Skill 等）变成点点点的桌面应用。

- **后台常驻**：菜单栏图标（点开主窗口），窗口关了 App 不退
- **人设切换**：通过修改 Hermes SOUL.md / MEMORY.md 实现
- **侧边栏 15 个页签**：状态 / 终端 / Dashboard / Workspace / 角色 / 记忆 / MCP / Skills / Tokens / 网络 / 主题 / 模型 / 高级 / 智能体 / 运维

## 当前状态

macOS MVP，19 项功能已实现：

- 装/卸/备/更 Hermes（GitHub release 下载 + ditto 解压）
- 启动/停止/重启 Hermes gateway
- Dashboard 一键开关 + 子页管理
- 内嵌终端（PTY → Hermes CLI 子进程）
- 多 workspace profile 切换（SOUL.md / MEMORY.md / USER.md 编辑）
- MCP server 管理 / SkillHub / Token 监控
- CN 网络加速（挨个探测候选源，选出能用的那几个，安装与更新走镜像，Hermes 子进程带上国内源的环境变量）
- 梯子代理（填了地址就给 Hermes 子进程带上 `HTTP_PROXY` / `HTTPS_PROXY`）
- 主题系统 / 模型管理 / cmd+滚轮调字号 / Web Search 切换
- Agent 群聊（多 profile 并行）
- 三语 i18n（zh-Hans / en / ja）
- **108 个单元测试全过，Debug macOS BUILD SUCCEEDED**

功能逐项状态见 [docs/功能清单.md](docs/功能清单.md)。

## 快速开始

```bash
git clone https://github.com/XiJian-Development-Group/XiJian.git
cd XiJian/macapp
xcodegen generate
xcodebuild -project XiJianManager.xcodeproj -scheme XiJianManager -configuration Debug build
open build/Debug/XiJianManager.app
```

## 开发命令

```bash
# 跑全部单元测试
xcodebuild -project XiJianManager.xcodeproj -scheme XiJianManager test

# 仅 build（不跑测试）
xcodebuild -project XiJianManager.xcodeproj -scheme XiJianManager build
```

## 架构

```
macapp/
  ├── project.yml            # XcodeGen 工程定义（唯一事实来源）
  ├── Configs/               # Debug / Release xcconfig
  ├── Resources/             # Assets.xcassets / Localizable.xcstrings
  ├── Sources/
  │   ├── Services/          # 全部业务逻辑（唯一允许碰 Hermes 的地方）
  │   ├── Models/            # 数据模型
  │   ├── ViewModels/
  │   ├── Views/             # SwiftUI 界面
  │   ├── Theme/             # AppTheme / DesignSystem
  │   ├── App.swift          # @main + AppDelegate（菜单栏）
  │   └── Localization.swift
  └── Tests/                 # XCTest（19 个文件，108 个用例）
```

三个 target：`XiJianManagerKit`（framework，全部业务代码）、`XiJianManager`（application，只有 App.swift）、`XiJianManagerTests`。

## 设计原则

1. **macOS only**：单一目标平台，最佳 macOS 体验（按用户偏好牺牲跨平台维护成本）
2. **全 Swift**：不内嵌 Python runtime，PTY → Hermes CLI 子进程
3. **人设 = 文件**：角色 / 世界 / 记忆全部走纯 markdown / YAML，手改即时生效
4. **Service 是唯一碰 Hermes 的地方**：View 不直接跑 shell、不直接读 `~/.hermes/`

## 不做什么

- Windows / Linux 版本（明确范围外）
- Android / iOS 伴侣端（暂不做）
- 3D 模型、桌宠、壁纸模式
- 自建聊天逻辑——聊天完全靠 Hermes Agent，隙间只嵌终端

## 文档

见 [docs/README.md](docs/README.md) 文档地图。

## License

MIT
