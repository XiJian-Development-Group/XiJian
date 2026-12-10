# XiJian → Hermes Manager 转型 Implementation Plan

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.
> **For the user:** Phase 1 完成停下来等手测确认升正式版；Phase 2 完成**真的停下**等 review（按用户原话「第二阶段完成后再停下」= 选项 3）。

**Goal:** 把「隙间」从二次元聊天产品转型为 Hermes Agent 的 macOS 桌面管理器（Swift 原生，单 macOS 平台）。19 项功能分 5 阶段交付，全程 Swift 实现；删除 Core Python 后端，剧情系统备份后冻结。

**Architecture:** SwiftUI app + 后台常驻菜单栏 + Swift Subprocess/PTY 子进程管理 hermes CLI + SwiftPM 单工程（macapp 重命名）。Core / DevKit Python 代码删除，剧情系统 P0-P4 备份到 archive 分支冻结。所有 hermes 配置（config.yaml/.env/SOUL.md）走 Swift 文件读写，不调 hermes API。

**Tech Stack:**
- Swift 5.9（Xcode 27 toolchain 6.4 编译，语法版本 `-swift-version 5`，新模块可局部 `-swift-version 6` 严格并发）
- macOS 26.0+ deployment target
- SwiftUI + AppKit（NSStatusItem / NSMenu / Darwin.openpty）
- SwiftPM 包管理（XcodeGen 生成 .xcodeproj）
- Hermes CLI subprocess（不用 PythonKit，不用内嵌 Python）

---

## 0. 全局上下文与约束

### 用户硬性偏好（来自 memory，必须遵守）
- 自动 commit 不 push（XiJian 例外）
- 全项目 prerelease 硬规矩：tag push → 立刻标 prerelease → 等手测通过 → 升正式版
- 公开文本（README/release notes）必须过 humanizer-zh
- 仓库文档不要写只对 AI 助手有意义的指令
- 文件交付前真实自检（多步任务最终交付前必须 cat/grep 核对）
- 「适合所有人使用」= 普通用户 / 创作者 / 开发者三档，按人群开放不同 UI
- 「基于修改人设等文件实现」= 人设是纯 markdown + YAML 文件，手改即时生效
- Swift 6 允许用但要保证不出问题（每个新文件 build 验证）

### 不动的边界
- `~/.hermes/`（用户 Hermes 主目录）只读不写
- `~/.hermes/SOUL.md / MEMORY.md / USER.md` 通过 hermes CLI 编辑，不直接覆盖
- 现有 macapp Swift 代码（15249 行）保留，只删 `ChatView` / `VoiceCallView` / `CoreManager` 等聊天专属模块

### 工作目录
- 主项目：`~/Documents/MyProjects/XiJian/`
- plan 文件：`.hermes/plans/2026-10-11-pivot-to-hermes-manager.md`
- 阶段报告：Apple Note `隙间>功能清单v3·阶段报告-vN`（不写主备忘）
- 进度提醒：Apple Reminders `隙间` list

---

## 1. 5 阶段总览

| Phase | 周期 | 功能项 | 交付 |
|---|---|---|---|
| **Phase 1** | ~3 周 | 1, 7, 8 + 6 部分（前置） | Hermes 安装/卸载/备份/更新、Dashboard 一键开关、内嵌终端 PTY 对话、macOS 后台常驻菜单栏 app |
| **Phase 2** | ~3 周 | 2, 3, 4, 11 + 6 完整 | 三语本地化、Workspace 切换、角色管理（SOUL.md 编辑器）、记忆管理、CN 网络完整适配。**完成后真停下等 review** |
| **Phase 3** | ~3 周 | 5, 9, 10, 13 部分 | 远程 Hermes、SSH 管理、MCP 管理、SkillHub、Token 监控（菜单栏 + desktop widget） |
| **Phase 4** | ~2 周 | 13 完整, 14, 15, 16, 17, 18 | API 余额完整、websearch 切换、主题系统、模型管理（多 provider + keychain）、滑动变祖器、Dashboard 子页管理 |
| **Phase 5** | 按需 | 19（Agent 群聊） | 多 hermes 实例并行 + UI 排版 |
| **延后** | 永远 | 12（桌宠） | 留 stub，等其他功能稳定 |

---

## 2. Phase 1 详细任务清单

### 任务 1.0：工作区整理 + 分支备份

**目标：** 清理工作区未提交改动，把剧情系统 P0-P4 备份到独立分支冻结。

**Files:**
- Create: branch `archive/plot-system-P0P4-2026-10-11`
- Create: `archive/plot-system-P0P4-2026-10-11/README.md`（说明剧情代码归档原因）
- Modify: working tree（删 AGENTS.md，处理 devkit/ui 三件套）

**Step 1: 处理未提交改动**
```bash
cd ~/Documents/MyProjects/XiJian
git log -1 --format='%H' devkit/ui/devkit.css  # 看上次改动时间
# 如果是 opencode 历史残留 → revert；如果是真实未提交工作 → stash
git checkout HEAD -- devkit/ui/devkit.css devkit/ui/devkit.js devkit/ui/index.html
git rm AGENTS.md
```
预期：`git status` 干净或只剩核心目录（剧情相关的预期会被第 2 步处理）

**Step 2: 剧情代码备份**
```bash
git checkout -b archive/plot-system-P0P4-2026-10-11
git checkout main
# 剧情文件路径（根据代码调研结果确认）
# plot_runtime.py 在 core/xijian_api/stubs/plot_runtime.py（1459 行）
# plot_step.py / plot_scheduler.py / plot_playback.py / plot_saves_bucket.py 在 core/tests/
# condition_eval.py 在 core/xijian_api/stubs/condition_eval.py
# plot_editor.py / motion_editor.py 在 devkit/
# plot_settings_view 在 macapp/Sources/Views/
git tag -a plot-system-snapshot-before-freeze -m "剧情系统 P0-P4 冻结前快照"
```

**Step 3: 写归档 README**
```bash
mkdir -p archive/plot-system-P0P4-2026-10-11
```
内容：解释 P0-P4 投入、设计文档位置（`docs/openapi.yaml` 内 galgame 段落 + `docs/notes.md` 历史记录 + git log commit `a6a9d0a` `5b2bb89` `f027674` `8998d08` `4d1dede`）、未来复活路径（`git checkout plot-system-snapshot-before-freeze`）

**Step 4: Commit**
```bash
git add archive/
git commit -m "chore(archive): freeze plot system P0-P4 for future revival"
```

---

### 任务 1.1：项目元数据重命名

**目标：** macapp target / bundle id / module 名称更新为 XiJianManager。

**Files:**
- Modify: `macapp/project.yml`
- Modify: `macapp/Sources/Info.plist`
- Modify: `macapp/Sources/Entitlements.entitlements`

**Step 1: 改 project.yml**
```yaml
# 旧：
#   bundleId: com.skyc8266.xijian.macapp-dev
#   deploymentTarget: macOS "14.0"
#   swiftVersion: "5.9"
#   xcodeVersion: "15.0"
# 新：
bundleId: com.skyc8266.xi-jian-manager-dev
deploymentTarget:
  macOS: "26.0"
swiftVersion: "5.9"  # 仍 5.9 语法（避免 15249 行现有代码并发检查爆炸），按需 -swift-version 6
xcodeVersion: "27.0"
target:
  XiJianManager:  # 旧 XiJian
    type: application
    ...
  XiJianManagerKit:  # 旧 XiJianKit
    type: framework
    ...
  XiJianManagerTests:  # 旧 XiJianTests
    type: bundle.unit-test
```

**Step 2: 改 Info.plist**
```xml
<key>CFBundleName</key><string>XiJianManager</string>
<key>CFBundleExecutable</key><string>XiJianManager</string>
<key>CFBundleIdentifier</key><string>com.skyc8266.xi-jian-manager-dev</string>
```

**Step 3: 改 project.yml bundleIdPrefix**
```yaml
options:
  bundleIdPrefix: com.skyc8266.xi-jian-manager
```

**Step 4: 生成 Xcode 工程**
```bash
cd ~/Documents/MyProjects/XiJian/macapp
xcodegen generate
```
预期：`Generated project successfully` 包含 3 个 target

**Step 5: 编译验证**
```bash
xcodebuild -project XiJian.xcodeproj -scheme XiJianManager -configuration Debug build
```
预期：BUILD SUCCEEDED。如果有 SWIFT_VERSION 相关错（如 `var body: some View` 警告升级到错误），记录后单独修。

**Step 6: Commit**
```bash
cd ~/Documents/MyProjects/XiJian
git add macapp/
git commit -m "refactor(macapp): rename target to XiJianManager, deployment target macOS 26.0"
```

---

### 任务 1.2：删除聊天专属 SwiftUI 模块

**目标：** 移除 `ChatView` / `VoiceCallView` / `CoreManager` / `WebSocketClient` / `APIClient` / `AudioRecorder` / `VoiceCallService` / `TouchBarController` / `ModelViewModel` / `CharacterViewModel` / `WorldViewModel` / `PackViewModel` / `MemoryViewModel` / `VoiceCallViewModel` / `MemoryView` / `CharacterDetailView` / `WorldDetailView` / `PackListView` / `CharacterListView` / `WorldListView` / `ImportPackSheet` / `PlotSettingsView` / `OnboardingView` / `FireworksView` / `BackgroundLayerView` / `CharacterStatRing` 等聊天/剧情专属 UI。

**Files:**
- Delete: `macenes/ChatView.swift`, `VoiceCallView.swift`, `MemoryView.swift`, `CharacterDetailView.swift`, `WorldDetailView.swift`, `PackListView.swift`, `CharacterListView.swift`, `WorldListView.swift`, `ImportPackSheet.swift`, `PlotSettingsView.swift`, `OnboardingView.swift`, `FireworksView.swift`, `BackgroundLayerView.swift`, `CharacterStatRing.swift`
- Delete: `Services/CoreManager.swift`, `WebSocketClient.swift`, `APIClient.swift`, `AudioRecorder.swift`, `VoiceCallService.swift`, `TouchBarController.swift`
- Delete: `ViewModels/ChatViewModel.swift`, `VoiceCallViewModel.swift`, `MemoryViewModel.swift`, `CharacterViewModel.swift`, `WorldViewModel.swift`, `PackViewModel.swift`, `ModelManagementView.swift`
- Delete: `Models/BackgroundSettings.swift`, `Models/UserProfileSettings.swift`
- Delete: `Views/BackupSettingsView.swift`, `ProfileSettingsViews.swift`, `SafetySettingsView.swift`, `ConfigSections.swift`, `KeyValueListEditor.swift`, `StateFieldRow.swift`, `AIBackendSettingsView.swift`
- Modify: `Views/ContentView.swift`（删除对这些视图的引用，只保留主窗口 + sidebar + 占位终端面板）
- Modify: `ViewModels/AppViewModel.swift`（删除 CharacterViewModel 引用）

**Step 1: 备份将被删的代码（仅本地，不 commit）**
```bash
mkdir -p /tmp/xijian-2026-10-11-backup/
cp ~/Documents/MyProjects/XiJian/macapp/Sources/Views/*.swift /tmp/xijian-2026-10-11-backup/
cp ~/Documents/MyProjects/XiJian/macapp/Sources/Services/*.swift /tmp/xijian-2026-10-11-backup/
cp ~/Documents/MyProjects/XiJian/macapp/Sources/ViewModels/*.swift /tmp/xijian-2026-10-11-backup/
ls /tmp/xijian-2026-10-11-backup/ | wc -l
```
预期：约 50 个 swift 文件备份完成

**Step 2: git rm 删除**
```bash
cd ~/Documents/MyProjects/XiJian
git rm macapp/Sources/Views/ChatView.swift \
       macapp/Sources/Views/VoiceCallView.swift \
       ... # 列出全部要删的 swift 文件
```

**Step 3: 修 ContentView.swift 移除引用**
具体编辑依赖现有实现，需读后改。原则：保留 sidebar + 主窗口框架，删除所有具体视图的引用，用 placeholder `Text("Phase 2 / 3 / 4 实现")` 占位。

**Step 4: 修 AppViewModel.swift 移除引用**

**Step 5: 编译验证**
```bash
cd ~/Documents/MyProjects/XiJian/macapp
xcodebuild -project XiJian.xcodeproj -scheme XiJianManager -configuration Debug build 2>&1 | tail -30
```
预期：BUILD SUCCEEDED。如果失败 → 修引用，直到通过。

**Step 6: Commit**
```bash
cd ~/Documents/MyProjects/XiJian
git add macapp/
git commit -m "refactor(macapp): remove chat/plot/character dedicated UI for Hermes Manager pivot"
```

---

### 任务 1.3：删除 Core / DevKit Python 后端

**目标：** 删除 `core/` 和 `devkit/` 整个目录（剧情代码已备份到 archive 分支）。

**Files:**
- Delete: `core/` (60K 行 Python)
- Delete: `devkit/` (49K 行 Python)
- Delete: `macapp/Resources/Core/`（core 资源）
- Delete: `docs/api.md`, `docs/openapi.yaml`, `docs/AIBackend.md`, `docs/CorestartupGuide.md`, `docs/Deps.md`, `docs/eval/`, `docs/md2pdf/`, `docs/已弃置/`, `docs/BuildGuide.md`
- Delete: `devkit_data/`, `Config/`
- Delete: `scripts/`（如果仅 core 启动相关）
- Modify: `docs/macapp.md`（删 core 引用，重写为「隙间管理器 macOS 端」说明）
- Modify: `docs/Dev.md`（删或重写）
- Modify: `docs/MCP.md`（Phase 3 再用）

**Step 1: 备份全部 python 代码到 archive（仅本地，不 commit）**
```bash
mkdir -p /tmp/xijian-python-archive-2026-10-11/
cp -R ~/Documents/MyProjects/XiJian/core /tmp/xijian-python-archive-2026-10-11/
cp -R ~/Documents/MyProjects/XiJian/devkit /tmp/xijian-python-archive-2026-10-11/
```

**Step 2: git rm 删除**
```bash
cd ~/Documents/MyProjects/XiJian
git rm -r core/ devkit/ macapp/Resources/Core/ docs/api.md docs/openapi.yaml docs/AIBackend.md docs/CorestartupGuide.md docs/Deps.md docs/eval/ docs/md2pdf/ docs/已弃置/ docs/BuildGuide.md devkit_data/ Config/ scripts/
```

**Step 3: 修 docs/macapp.md**
按新的"隙间管理器 macOS 端"定位重写。

**Step 4: 修 macapp 项目配置**
project.yml 里如果有 `Copy Core Resources` postBuildScript → 删除。

**Step 5: 编译验证**
```bash
cd ~/Documents/MyProjects/XiJian/macapp
xcodegen generate
xcodebuild -project XiJian.xcodeproj -scheme XiJianManager -configuration Debug build 2>&1 | tail -30
```
预期：BUILD SUCCEEDED（chat 视图都删了，UI 只是骨架）

**Step 6: Commit**
```bash
cd ~/Documents/MyProjects/XiJian
git add -A
git commit -m "feat(pivot): delete Core/DevKit Python backend, transition to Swift-only Hermes Manager"
```

---

### 任务 1.4：HermesInstaller 模块（TDD）

**目标：** Swift 模块检测/下载/安装/卸载 hermes，支持 GitHub release、自定义路径、CN 镜像。

**Files:**
- Create: `macapp/Sources/Services/HermesInstaller.swift`（600 行）
- Create: `macapp/Sources/Models/HermesInstallOptions.swift`（80 行）
- Create: `macapp/Sources/Models/InstallError.swift`（50 行）
- Create: `macapp/Tests/HermesInstallerTests.swift`（300 行）

**Step 1: 写失败测试（test 检测已安装）**
```swift
// macapp/Tests/HermesInstallerTests.swift
import XCTest
@testable import XiJianManagerKit

final class HermesInstallerTests: XCTestCase {
    func test_detectInstalled_whenHermesInPath_returnsTrue() async throws {
        // fixture: 在 tmp 创建 fake hermes 脚本
        let tmpDir = ... ; let bin = tmpDir.appendingPathComponent("hermes")
        try "#!/bin/sh\necho fake\n".write(to: bin, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: bin.path)
        // 注入 PATH
        let installer = HermesInstaller(searchPaths: [tmpDir.path])
        let status = await installer.detect()
        XCTAssertTrue(status.installed)
        XCTAssertEqual(status.path, bin.path)
    }
}
```

**Step 2: 跑测试确认 fail**
```bash
cd ~/Documents/MyProjects/XiJian/macapp
xcodebuild test -project XiJian.xcodeproj -scheme XiJianManager -only-testing:XiJianManagerTests/HermesInstallerTests/test_detectInstalled_whenHermesInPath_returnsTrue
```
预期：编译失败（HermesInstaller 类型未定义）

**Step 3: 实现 detect() 最小版本**
```swift
// macapp/Sources/Models/HermesInstallOptions.swift
public struct HermesInstallOptions {
    public var installPath: URL  // 默认 ~/.hermes
    public var noCAVerify: Bool  // 默认 false
    public var mirrorCN: Bool    // 默认 false
    public var backupBeforeInstall: Bool  // 默认 true
}

// macapp/Sources/Models/InstallError.swift
public enum InstallError: Error, LocalizedError {
    case hermesAlreadyInstalled(path: URL)
    case downloadFailed(url: URL, status: Int)
    case extractFailed(reason: String)
    case backupFailed(reason: String)
    case networkError(underlying: Error)
    public var errorDescription: String? { ... }
}

// macapp/Sources/Services/HermesInstaller.swift
public actor HermesInstaller {
    public struct Status { let installed: Bool; let path: URL?; let version: String? }
    private let searchPaths: [String]
    private let fileManager: FileManager
    public init(searchPaths: [String] = ["/usr/local/bin", "/opt/homebrew/bin", "~/.local/bin/bin "/usr/bin"], fileManager: FileManager = .default) {
        self.searchPaths = searchPaths
        self.fileManager = fileManager
    }
    public func detect() async -> Status {
        for path in searchPaths {
            let url = URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
                .appendingPathComponent("hermes")
            if fileManager.isExecutableFile(atPath: url.path) {
                let version = await runVersionProbe(at: url)
                return Status(installed: true, path: url, version: version)
            }
        }
        return Status(installed: false, path: nil, version: nil)
    }
    private func runVersionProbe(at path: URL) async -> String? {
        // `hermes --version` 调用，解析输出
        ...
    }
    public func install(options: HermesInstallOptions) async throws { ... }
    public func uninstall(options: HermesInstallOptions) async throws { ... }
    public func backup(installPath: URL, to destination: URL) async throws { ... }
    public func restore(from backup: URL, to installPath: URL) async throws { ... }
    public func checkForUpdate(currentVersion: String?) async throws -> Release? { ... }
    public func update(options: HermesInstallOptions, targetVersion: String?) async throws { ... }
}
```

**Step 4: 跑测试确认 pass**
```bash
cd ~/Documents/MyProjects/XiJian/macapp
xcodebuild test -project XiJian.xcodeproj -scheme XiJianManager -only-testing:XiJianManagerTests/HermesInstallerTests/test_detectInstalled_whenHermesInPath_returnsTrue
```
预期：1 passed

**Step 5: 写 install 完整测试（用本地 fixture tarball）**
参照 detect 测试模式，create tarball fixture，模拟下载、extract、安装流程。

**Step 6: 实现 install 完整逻辑**
- GitHub release API: `https://api.github.com/repos/[owner]/hermes-agent/releases/latest`
- 下载 wheel / tarball（默认 hermes-agent 仓库，用户可配置 owner/repo）
- 备份现有 `~/.hermes` 到 `~/Documents/XiJianBackups/<timestamp>.tar.gz`
- 解压到目标路径
- `--no-ca-verify` 标志写 config.yaml
- `mirrorCN` 切换到 GitHub 镜像列表（gh-proxy.com / fastgit.org / mirror.ghproxy.com）

**Step 7: uninstall / backup / restore / update 测试 + 实现（按同样模式）**

**Step 8: Commit**
```bash
cd ~/Documents/MyProjects/XiJian
git add macapp/Sources/Services/HermesInstaller.swift \
        macapp/Sources/Models/HermesInstallOptions.swift \
        macapp/Sources/Models/InstallError.swift \
        macapp/Tests/HermesInstallerTests.swift
git commit -m "feat(installer): HermesInstaller module with detect/install/uninstall/backup/update"
```

---

### 任务 1.5：HermesProcess 模块（启动/停止/健康检查）

**目标：** Swift 管理 hermes CLI 子进程：启动、停止、重启、健康检查、日志 tail。

**Files:**
- Create: `macapp/Sources/Services/HermesProcess.swift`（400 行）
- Create: `macapp/Sources/Services/LogTailer.swift`（120 行）
- Create: `macapp/Tests/HermesProcessTests.swift`（250 行）

**Step 1: 失败测试（start + healthCheck）**
```swift
final class HermesProcessTests: XCTestCase {
    func test_startAndStop_localEcho() async throws {
        // 用 /bin/echo 模拟 hermes（立刻退出）
        let proc = HermesProcess(command: "/bin/echo", args: ["hello"], healthCheck: { _ in true })
        try await proc.start()
        try await Task.sleep(nanoseconds: 100_000_000)
        try await proc.stop()
        let exit = try await proc.exitCode()
        XCTAssertEqual(exit, 0)
    }
}
```

**Step 2: 实现 HermesProcess 最小骨架**
```swift
public actor HermesProcess {
    public enum State { case stopped, starting, running, stopping, crashed(Int32) }
    public struct Config {
        public var command: String
        public var args: [String]
        public var environment: [String: String]
        public var workingDirectory: URL?
        public var logFile: URL
        public var healthCheck: (@Sendable (HermesProcess) async -> Bool)?
    }
    public let id: UUID
    private(set) public var state: State = .stopped
    private var process: Process?
    public init(config: Config, id: UUID = UUID()) { ... }
    public func start() async throws { ... }
    public func stop(timeout: TimeInterval = 5) async throws { ... }
    public func restart() async throws { ... }
    public func isHealthy() async -> Bool { ... }
    public func exitCode() async throws -> Int32? { ... }
}
```

**Step 3: 实现 LogTailer（基于 FileHandle）**
```swift
public actor LogTailer {
    public func tail(file: URL, onLine: @escaping @Sendable (String) -> Void) async throws { ... }
    public func stop() async { ... }
}
```

**Step 4: 健康检查测试（端口 9119）**
```swift
func test_healthCheck_whenPort9119Open_returnsTrue() async throws {
    // 起一个本地 TCP listener on 9119
    let listener = try NetworkListener(port: 9119)
    let proc = HermesProcess(config: HermesProcess.Config(command: "/bin/sleep", args: ["60"]))
    try await proc.start()
    let healthy = await proc.isHealthy()
    XCTAssertTrue(healthy)
    try await proc.stop()
    listener.stop()
}
```

**Step 5: 实现 NetworkListener 简单包装（GCDWebServer 或自研 BSD socket）**
自研 BSD socket：
```swift
public actor NetworkListener {
    private let port: Int
    private var listenSocket: Int32 = -1
    public init(port: Int) throws { ... }
    public func stop() { ... }
    public var port: Int { port }
}
```

**Step 6: Commit**
```bash
cd ~/Documents/MyProjects/XiJian
git add macapp/Sources/Services/HermesProcess.swift \
        macapp/Sources/Services/LogTailer.swift \
        macapp/Sources/Models/NetworkListener.swift \
        macapp/Tests/HermesProcessTests.swift
git commit -m "feat(process): HermesProcess subprocess management with health check and log tailing"
```

---

### 任务 1.6：PTYTerminal 模块（内嵌终端核心）

**目标：** Swift 封装 `Darwin.openpty()` + ANSI 解析器 + SwiftUI 终端视图。

**Files:**
- Create: `macapp/Sources/Services/PTYTerminal.swift`（400 行）
- Create: `macapp/Sources/Services/ANSIParser.swift`（200 行）
- Create: `macapp/Sources/Views/TerminalView.swift`（150 行）
- Create: `macapp/Tests/PTYTerminalTests.swift`（200 行）
- Create: `macapp/Tests/ANSIParserTests.swift`（150 行）

**Step 1: 失败测试（PTY 创建）**
```swift
func test_ptySpawn_echoCommand() async throws {
    let pty = try await PTYTerminal.spawn(command: "/bin/echo", args: ["hello"])
    let output = try await pty.readUntilClose(timeout: 2.0)
    XCTAssertTrue(output.contains("hello"))
}
```

**Step 2: 实现 PTYTerminal**
```swift
public actor PTYTerminal {
    public struct Config {
        public var command: String
        public var args: [String]
        public var environment: [String: String]
        public var cols: Int = 80
        public var rows: Int = 24
    }
    public struct Output: Sendable {
        public let data: Data
        public let timestamp: Date
    }
    private var masterFD: Int32 = -1
    private var pid: pid_t = -1
    public static func spawn(config: Config) async throws -> PTYTerminal { ... }
    public func write(_ data: Data) async throws { ... }
    public func write(_ string: String) async throws { ... }
    public func read(timeout: TimeInterval) async throws -> Output? { ... }
    public func readUntilClose(timeout: TimeInterval) async throws -> String { ... }
    public func resize(cols: Int, rows: Int) async throws { ... }
    public func close() async { ... }
}
```

**Step 3: 实现 ANSIParser**
```swift
public struct ANSIParser {
    public enum Token { case text(String); case sgr([SGRCode]); case cursorMove(row: Int, col: Int); case clearScreen; case clearLine; case bell; case otherEscape(String) }
    public enum SGRCode { case reset; case bold; case italic; case underline; case fgColor(Int); case bgColor(Int); case inverse }
    public mutating func parse(_ data: Data) -> [Token] { ... }
}
```

**Step 4: ANS + PTY 集成测试**
```swift
func test_ansiRedText_renderedAsRedSpan() throws {
    var parser = ANSIParser()
    let tokens = parser.parse("\u{1B}[31mhello\u{1B}[0m".data(using: .utf8)!)
    // 验证 tokens: [.sgr([.fgColor(31)]), .text("hello"), .sgr([.reset])]
    XCTAssertEqual(tokens.count, 3)
}
```

**Step 5: TerminalView SwiftUI 视图**
```swift
public struct TerminalView: View {
    @ObservedObject var model: TerminalViewModel
    public var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(model.lines) { line in
                        line.renderedText()
                            .font(.system(size: 12, design: .monospaced))
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .id(line.id)
                    }
                }
                .padding(8)
            }
            .background(.black)
            .onAppear { model.attach() }
            .onDisappear { model.detach() }
        }
    }
}
```

**Step 6: TerminalViewModel（@MainActor）**
```swift
@MainActor
public final class TerminalViewModel: ObservableObject {
    public struct Line: Identifiable { public let id: UUID; public let tokens: [ANSIParser.Token] }
    @Published public private(set) var lines: [Line] = []
    private var pty: PTYTerminal?
    private var ansiParser = ANSIParser()
    public func attach() async { ... }
    public func detach() async { ... }
    public func send(_ string: String) async { ... }
}
```

**Step 7: Commit**
```bash
cd ~/Documents/MyProjects/XiJian
git add macapp/Sources/Services/PTYTerminal.swift \
        macapp/Sources/Services/ANSIParser.swift \
        macapp/Sources/Views/TerminalView.swift \
        macapp/Sources/ViewModels/TerminalViewModel.swift \
        macapp/Tests/PTYTerminalTests.swift \
        macapp/Tests/ANSIParserTests.swift
git commit -m "feat(terminal): PTYTerminal with ANSI parser and SwiftUI TerminalView"
```

---

### 任务 1.7：HermesCommandRunner + Dashboard 集成

**目标：** 包装 hermes CLI 命令（启动、停止、重启 gateway、查询 dashboard URL）。

**Files:**
- Create: `macapp/Sources/Services/HermesCommandRunner.swift`（300 行）
- Modify: `macapp/Sources/Services/HermesInstaller.swift`（增加 `dashboardURL` 计算）
- Create: `macapp/Tests/HermesCommandRunnerTests.swift`（150 行）

**Step 1: 失败测试**
```swift
func test_runDashboardStart_thenReturnPort() async throws {
    let runner = HermesCommandRunner(hermesPath: "/bin/echo")  // 模拟
    let port = try await runner.startGatewayAndAwaitPort(timeout: 5)
    XCTAssertGreaterThan(port, 0)
}
```

**Step 2: 实现 HermesCommandRunner**
```swift
public actor HermesCommandRunner {
    public enum Command {
        case gatewayStart
        case gatewayStop
        case gatewayRestart
        case listProfiles
        case switchProfile(String)
        case installSkill(gitURL: String)
        ...
        var arguments: [String] { ... }
    }
    private let hermesPath: URL
    public init(hermesPath: URL) { ... }
    public func run(_ command: Command) async throws -> CommandResult { ... }
    public func startGatewayAndAwaitPort(timeout: TimeInterval) async throws -> Int { ... }
}
```

**Step 3: 实现 dashboard URL 探测**
```swift
extension HermesCommandRunner {
    public func dashboardURL(port: Int) -> URL? {
        URL(string: "http://127.0.0.1:\(port)")
    }
    public func checkDashboardReachable(port: Int) async -> Bool { ... }
}
```

**Step 4: Commit**
```bash
git commit -m "feat(commands): HermesCommandRunner wrapping hermes CLI subprocess"
```

---

### 任务 1.8：菜单栏常驻 + 主窗口重组

**目标：** 菜单栏图标 + 后台常驻 + 主窗口（sidebar + 终端面板 + dashboard webview 占位 + 设置）。

**Files:**
- Modify: `macapp/Sources/App.swift`（删除 CoreManager 引用，重组窗口）
- Create: `macapp/Sources/Services/AppLifecycleManager.swift`（200 行，管理后台常驻 launchd plist）
- Create: `macapp/Sources/Views/MainSidebar.swift`（120 行）
- Create: `macapp/Sources/Views/DashboardPanelView.swift`（80 行，WKWebView 占位）
- Create: `macapp/Sources/Views/SettingsPanelView.swift`（150 行）

**Step 1: 改 App.swift 启动逻辑**
- 删除 `CoreManager.shared` 引用
- 新增 `AppLifecycleManager.shared`
- 菜单栏图标点击：显示主窗口（NSApp.activate + window orderFront）
- 后台常驻：launchd plist 写到 `~/Library/LaunchAgents/com.skyc8266.xi-jian-manager.plist`

**Step 2: 实现 AppLifecycleManager**
```swift
@MainActor
public final class AppLifecycleManager: ObservableObject {
    public static let shared = AppLifecycleManager()
    @Published public private(set) var hermesStatus: HermesProcess.State = .stopped
    @Published public private(set) var dashboardPort: Int? = nil
    private let installer = HermesInstaller()
    private var process: HermesProcess?
    private var runner: HermesCommandRunner?
    public func ensureHermesInstalled() async { ... }
    public func startGateway() async throws { ... }
    public func stopGateway() async throws { ... }
    public func restartGateway() async throws { ... }
}
```

**Step 3: MainSidebar 视图**
```swift
public struct MainSidebar: View {
    @EnvironmentObject var lifecycle: AppLifecycleManager
    public var body: some View {
        List {
            Section("Hermes") {
                Label(lifecycle.hermesStatus.label, systemImage: lifecycle.hermesStatus.iconName)
                Button("启动") { Task { try? await lifecycle.startGateway() } }
                Button("停止") { Task { try? await lifecycle.stopGateway() } }
                Button("重启") { Task { try? await lifecycle.restartGateway() } }
            }
            Section("工具") {
                NavigationLink("终端对话", destination: TerminalView(model: ...))
                NavigationLink("Dashboard", destination: DashboardPanelView())
                NavigationLink("设置", destination: SettingsPanelView())
            }
        }
        .listStyle(.sidebar)
    }
}
```

**Step 4: DashboardPanelView 用 WKWebView**
```swift
import WebKit
public struct DashboardPanelView: View {
    @EnvironmentObject var lifecycle: AppLifecycleManager
    public var body: some View {
        if let port = lifecycle.dashboardPort {
            WebView(url: URL(string: "http://127.0.0.1:\(port)")!)
                .frame(minWidth: 600, minHeight: 400)
        } else {
            ContentUnavailableView("Dashboard 未启动", systemImage: "globe", description: Text("点击侧栏「启动」按钮"))
        }
    }
}
struct WebView: NSViewRepresentable {
    let url: URL
    func makeNSView(context: Context) -> WKWebView { ... }
    func updateNSView(_ nsView: WKWebView, context: Context) { ... }
}
```

**Step 5: SettingsPanelView（hermes 安装路径、CN 镜像开关、CA 验证忽略）**

**Step 6: 编译验证**
```bash
cd ~/Documents/MyProjects/XiJian/macapp
xcodebuild -project XiJian.xcodeproj -scheme XiJianManager -configuration Debug build 2>&1 | tail -30
```
预期：BUILD SUCCEEDED

**Step 7: Commit**
```bash
cd ~/Documents/MyProjects/XiJian
git add macapp/
git commit -m "feat(ui): sidebar + terminal + dashboard + settings panels with menu bar resident"
```

---

### 任务 1.9：README + notes 重写

**目标：** README 整页重写（删「3D 模型 / 桌宠 / 主动聊天」等未实现承诺），docs/notes.md 加转型记录。

**Files:**
- Modify: `README.md`（重写）
- Create: `docs/decisions/2026-10-11-pivot-to-hermes-manager.md`（设计决策归档）
- Modify: `docs/notes.md`（新增 2026-10-11 条目）

**Step 1: 重写 README**
内容大纲：
- 项目名：隙间 / XiJianManager
- 定位：Hermes Agent 的 macOS 桌面管理器
- 5 大功能分组（按 19 项聚合）
- 安装/使用说明（先 macOS，Win/Linux 留 TODO）
- 不承诺未实现功能

**Step 2: 写决策档**
包含：转型原因、删除 Core 决策、保留 macOS 单平台决策、人设 = SOUL.md 决策、Swift 5.9 vs 6 决策。

**Step 3: 写 notes.md 条目**

**Step 4: 过 humanizer-zh 检查 README**

**Step 5: Commit**
```bash
git commit -m "docs: rewrite README for Hermes Manager pivot, add 2026-10-11 decision record"
```

---

### 任务 1.10：自检 + 跑单元测试

**目标：** Phase 1 全部单元测试通过（macOS + Linux CI 不适用，macOS 本地跑）。

**Step 1: 跑全部测试**
```bash
cd ~/Documents/MyProjects/XiJian/macapp
xcodebuild test -project XiJian.xcodeproj -scheme XiJianManager 2>&1 | tail -50
```
预期：所有测试 pass

**Step 2: 自检报告**
- 列出新增 swift 文件数 + 总 LOC
- 列出删除的 swift/python 文件数 + LOC
- 列出测试数 + pass/fail
- 列出 git commits（按时间顺序）
- 列出 git tag

**Step 3: 写阶段报告 Apple Note**
「隙间>功能清单v3·阶段报告-v1」
内容：Phase 1 完成清单 + 自检数据 + 用户手测指引

**Step 4: 加 Apple Reminder 到「隙间」list**
```
[Phase 1 完成] 待用户手测确认升正式版
due=今天
```

---

### 任务 1.11：tag → 立刻标 prerelease → 等手测

**Step 1: 创建 tag**
```bash
cd ~/Documents/MyProjects/XiJian
git tag -a macapp@v2.0.0-alpha.1 -m "Phase 1: Hermes Manager SwiftUI MVP (macOS only)"
git push origin macapp@v2.0.0-alpha.1
```
注意：不 push main，**只 push tag**（按自动 commit 不 push 规则）

**Step 2: 等用户手测回复"通过"**

**Step 3: 升正式版**
```bash
gh release edit macapp@v2.0.0-alpha.1 --prerelease=false
```

---

## 3. 风险与权衡

| 风险 | 严重度 | 缓解 |
|---|---|---|
| Swift 6 并发检查阻塞 build | 中 | 单文件验证；用 `-swift-version 5` 兜底 |
| PTY 在 sandbox 内受限 | 低 | macapp 已用沙盒，Hermes CLI 也在沙盒内；PTY 通信走子进程 |
| Hermes release API 限速（GitHub 60/hr） | 低 | CN 镜像列表 fallback |
| WKWebView 在 macOS 26 改动 | 中 | 用 WKWebView 稳定 API；不依赖 Safari 17 新特性 |
| 现有 15249 行 swift 代码改 deployment target 26 后 API 废弃 | 中 | 改完立刻 build，错就修；保持 Swift 5 语法 |
| launchd plist 后台常驻被 macOS 拦截 | 中 | 提供手动启动 fallback；签名 + notarize 后用户体验更好 |

---

## 4. 未决问题（用户拍板前我不会假设）

1. **GitHub Actions 是否配 macOS runner 跑测试？** 当前 macOS app 没有 CI（依赖手测）
2. **代码签名 / 公证**：Phase 1 是否需要正式签名？（影响本地分发体验）
3. **Hermes owner/repo 默认值**：`NousResearch/hermes-agent` 还是用户私有 fork？
4. **archive 分支保留多久**：永久保留剧情备份 vs 6 个月后清理

---

## 5. 阶段衔接流程

```
Phase 1 完成
  ↓
写 Apple Note 阶段报告
  ↓
加 Apple Reminder（你手测）
  ↓
git tag + push tag（不 push main）
  ↓
立刻 gh release edit --prerelease
  ↓
等你说"通过"
  ↓
gh release edit --prerelease=false
  ↓
继续 Phase 2
  ...
```

按你定的硬规矩：未经手测确认只能 Pre-release。
