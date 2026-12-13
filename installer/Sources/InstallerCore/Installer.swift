import Foundation

public enum InstallerError: LocalizedError {
    case missingPayload(String)
    case copyFailed(String, Error)
    case verificationFailed(String)
    case rollbackFailed(String)

    public var errorDescription: String? {
        switch self {
        case .missingPayload(let path): return "安装包缺少 \(path)"
        case .copyFailed(let path, let error): return "写入 \(path) 失败：\(error.localizedDescription)"
        case .verificationFailed(let reason): return "安装后验证失败：\(reason)"
        case .rollbackFailed(let reason): return "回滚失败：\(reason)"
        }
    }
}

/// 安装步骤。界面用它画分段节点，CLI 日志用 title。
public enum InstallStage: Int, CaseIterable, Sendable {
    case validate
    case stop
    case backup
    case copyCore
    case apps
    case shim
    case launchd
    case start
    case done

    public var title: String {
        switch self {
        case .validate: return "校验安装包"
        case .stop: return "停止旧版本"
        case .backup: return "备份旧版本"
        case .copyCore: return "复制 Core"
        case .apps: return "安装 Agent 与快捷入口"
        case .shim: return "写入命令行入口"
        case .launchd: return "写入 launchd 配置"
        case .start: return "启动 Core 与 Agent"
        case .done: return "完成"
        }
    }

    /// 进度条节点下方的短标签。
    public var shortTitle: String {
        switch self {
        case .validate: return "校验"
        case .stop: return "停止"
        case .backup: return "备份"
        case .copyCore: return "复制"
        case .apps: return "应用"
        case .shim: return "命令"
        case .launchd: return "自启"
        case .start: return "启动"
        case .done: return "完成"
        }
    }

    /// 这一步在整条进度上的起点。
    public var startFraction: Double {
        switch self {
        case .validate: return 0.0
        case .stop: return 0.04
        case .backup: return 0.10
        case .copyCore: return 0.20
        case .apps: return 0.62
        case .shim: return 0.72
        case .launchd: return 0.78
        case .start: return 0.84
        case .done: return 1.0
        }
    }

    public var number: Int { rawValue + 1 }
    public static var total: Int { allCases.count }
}

public struct InstallStatus {
    public var installed: Bool
    public var coreRunning: Bool
    public var corePort: Int?
    public var agentRunning: Bool
    public var coreVersion: String?
    public var payloadVersion: String?
    public var dataPath: String
}

public final class Installer {
    public let paths: InstallPaths
    public let payload: URL
    public let useLaunchctl: Bool
    public var log: (String) -> Void
    /// (进度 0…1, 当前步骤)
    public var progress: (Double, InstallStage) -> Void
    /// 1 表示第一次安装，2 表示失败后的自动重试。
    public private(set) var attempt = 1
    /// Core 启动等待上限。首装要迁移数据、释放 61 MB 的程序，
    /// 20 秒不够，会把一次正常安装误判成失败并触发整轮重试。
    public static let coreStartTimeout: TimeInterval = 90

    public init(
        paths: InstallPaths,
        payload: URL,
        useLaunchctl: Bool = true,
        log: @escaping (String) -> Void = { _ in },
        progress: @escaping (Double, InstallStage) -> Void = { _, _ in }
    ) {
        self.paths = paths
        self.payload = payload
        self.useLaunchctl = useLaunchctl
        self.log = log
        self.progress = progress
    }

    // MARK: - 校验

    public func validatePayload() throws {
        let fileManager = FileManager.default
        let required = [
            "core/xijian-api",
            "core/_internal",
            "core/webui/index.html",
            "agent/隙间 Agent.app",
            "launcher/隙间.app",
            "bin/xijian",
        ]
        for relative in required {
            let url = payload.appendingPathComponent(relative)
            guard fileManager.fileExists(atPath: url.path) else {
                throw InstallerError.missingPayload(relative)
            }
            log("校验通过：\(relative)")
        }
    }

    // MARK: - 安装

    /// 失败后的处理：
    /// - 文件已经写好、只是 Core 没起来：只重新注册 launchd 并等待，
    ///   不重装前面的步骤，界面也不会从第 1 步重来。
    /// - 其它错误（缺文件、写盘失败）：重试没有意义，直接抛出。
    public func installWithRetry() throws {
        self.attempt = 1
        log("开始安装（第 1 次）")
        do {
            try install()
            return
        } catch {
            log("第 1 次安装失败：\(error.localizedDescription)")
            guard isRetryable(error) else { throw error }
        }

        // 只重试启动阶段；文件已经写好了，不再从第 1 步复制一遍。
        self.attempt = 2
        log("开始重试（第 2 次）：只重新注册 Core 并等待它响应")
        Thread.sleep(forTimeInterval: 1.0)
        progress(InstallStage.start.startFraction, .start)
        do {
            let coreStarted = Launchd.bootstrap(plist: paths.corePlist, useLaunchctl: useLaunchctl)
            log(coreStarted ? "launchd 已接受 Core（重试）" : "launchd 仍未接受 Core（重试）")
            let agentStarted = Launchd.bootstrap(plist: paths.agentPlist, useLaunchctl: useLaunchctl)
            if !agentStarted { log("注意：launchd 仍未接受 Agent（重试）") }
            try waitForCore()
            progress(InstallStage.done.startFraction, .done)
            log("安装完成（重试启动成功）")
        } catch {
            log("重试启动仍失败：\(error.localizedDescription)")
            throw error
        }
    }

    /// 只有等待 Core 响应超时才值得重试；其它失败重试只会让用户看两遍同样的错误。
    func isRetryable(_ error: Error) -> Bool {
        if case InstallerError.verificationFailed = error { return true }
        return false
    }

    public func install() throws {
        let fileManager = FileManager.default
        progress(InstallStage.validate.startFraction, .validate)
        log("校验安装包：\(payload.path)")
        try validatePayload()

        let hadPreviousInstall = fileManager.fileExists(atPath: paths.coreBinary.path)
        progress(InstallStage.stop.startFraction, .stop)
        log("停止正在运行的旧版本")
        try stopServices()

        for directory in [paths.support, paths.core, paths.tmp, paths.logs, paths.launchAgents, paths.applications, paths.binDirectory] {
            try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)
        }
        log("目录已就绪：\(paths.core.path)")

        progress(InstallStage.backup.startFraction, .backup)
        let backup = try backupProgramFiles()
        log(backup.map { "旧版本已备份到 \($0.path)" } ?? "没有旧版本需要备份")

        do {
            progress(InstallStage.copyCore.startFraction, .copyCore)
            log("复制 Core（约 \(payloadSizeMB()) MB）到 \(paths.core.path)")
            try copyProgramFiles()
            progress(InstallStage.apps.startFraction, .apps)
            log("安装 Agent 与快捷入口")
            try copyApps()
            removeLegacyAgent()
            progress(InstallStage.shim.startFraction, .shim)
            try writeShim()
            progress(InstallStage.launchd.startFraction, .launchd)
            try writePlists()
        } catch {
            log("写入失败，回滚到旧版本")
            try rollback(from: backup, hadPreviousInstall: hadPreviousInstall)
            throw error
        }

        if useLaunchctl {
            progress(InstallStage.start.startFraction, .start)
            log("向 launchd 注册 Core：\(paths.corePlist.path)")
            let coreStarted = Launchd.bootstrap(plist: paths.corePlist, useLaunchctl: true)
            log(coreStarted ? "launchd 已接受 Core" : "launchd 没有接受 Core，继续等待它自己启动")
            log("向 launchd 注册 Agent：\(paths.agentPlist.path)")
            let agentStarted = Launchd.bootstrap(plist: paths.agentPlist, useLaunchctl: true)
            if !coreStarted { log("注意：launchd 没有接受 Core，稍后查看 \(paths.logs.path)") }
            if !agentStarted { log("注意：launchd 没有接受 Agent") }
            try waitForCore()
        }

        progress(InstallStage.done.startFraction, .done)
        log("安装完成")
    }

    func payloadSizeMB() -> Int {
        let result = Shell.run("/usr/bin/du", ["-sm", payload.appendingPathComponent("core").path])
        return Int(result.output.split(separator: "\t").first ?? "0") ?? 0
    }

    func removeLegacyAgent() {
        let legacy = paths.legacyAgentApp
        guard FileManager.default.fileExists(atPath: legacy.path) else { return }
        log("清理旧位置的 Agent：\(legacy.path)")
        try? FileManager.default.removeItem(at: legacy)
    }

    func backupProgramFiles() throws -> URL? {
        let fileManager = FileManager.default
        let existing = paths.backupNames.filter {
            fileManager.fileExists(atPath: paths.core.appendingPathComponent($0).path)
        }
        guard !existing.isEmpty else { return nil }

        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withYear, .withMonth, .withDay, .withTime]
        let stamp = formatter.string(from: Date()).replacingOccurrences(of: ":", with: "-")
        let directory = paths.backups.appendingPathComponent(stamp, isDirectory: true)
        try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)

        for name in existing {
            let source = paths.core.appendingPathComponent(name)
            let destination = directory.appendingPathComponent(name)
            log("备份 \(source.path) → \(destination.path)")
            try fileManager.moveItem(at: source, to: destination)
        }
        return directory
    }

    func rollback(from backup: URL?, hadPreviousInstall: Bool) throws {
        let fileManager = FileManager.default
        // 先清掉写了一半的新文件（含 Agent）
        for name in paths.backupNames {
            let url = paths.core.appendingPathComponent(name)
            try? fileManager.removeItem(at: url)
        }
        guard let backup else {
            if !hadPreviousInstall { return }
            throw InstallerError.rollbackFailed("没有可用的备份")
        }
        for name in (try? fileManager.contentsOfDirectory(atPath: backup.path)) ?? [] {
            let source = backup.appendingPathComponent(name)
            let destination = paths.core.appendingPathComponent(name)
            try fileManager.moveItem(at: source, to: destination)
        }
        try? fileManager.removeItem(at: backup)
    }

    func copyProgramFiles() throws {
        let fileManager = FileManager.default
        let names = paths.programNames
        for (index, name) in names.enumerated() {
            // 复制是大头，按文件把 0.20→0.62 这一段填满，日志也逐个写。
            let fraction = 0.20 + 0.42 * Double(index) / Double(max(1, names.count))
            progress(fraction, .copyCore)
            let source = payload.appendingPathComponent("core/\(name)")
            let destination = paths.core.appendingPathComponent(name)
            log("复制 \(source.path) → \(destination.path)")
            try? fileManager.removeItem(at: destination)
            // ditto 处理大量小文件比 FileManager 逐个复制快得多。
            if Shell.ditto(source, destination) { continue }
            log("ditto 复制失败，改用 FileManager 逐个复制：\(name)")
            do {
                try fileManager.copyItem(at: source, to: destination)
            } catch {
                throw InstallerError.copyFailed(destination.path, error)
            }
        }
        try fileManager.setAttributes([.posixPermissions: 0o755], ofItemAtPath: paths.coreBinary.path)
    }

    func copyApps() throws {
        let fileManager = FileManager.default
        let pairs = [
            ("agent/隙间 Agent.app", paths.agentApp),
            ("launcher/隙间.app", paths.launcherApp),
        ]
        for (index, pair) in pairs.enumerated() {
            let (source, destination) = pair
            progress(0.62 + 0.10 * Double(index) / Double(max(1, pairs.count)), .apps)
            let sourceURL = payload.appendingPathComponent(source)
            log("安装 \(sourceURL.path) → \(destination.path)")
            try? fileManager.removeItem(at: destination)
            if Shell.ditto(sourceURL, destination) { continue }
            log("ditto 复制失败，改用 FileManager 逐个复制：\(source)")
            do {
                try fileManager.copyItem(at: sourceURL, to: destination)
            } catch {
                throw InstallerError.copyFailed(destination.path, error)
            }
        }
    }

    func writeShim() throws {
        let script = """
        #!/bin/sh
        # 隙间命令行入口，由安装器生成；升级时会被覆盖。
        exec "\(paths.coreBinary.path)" "$@"
        """
        try script.write(to: paths.cliShim, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: paths.cliShim.path)
        log("写入命令行入口：\(paths.cliShim.path)")
    }

    func writePlists() throws {
        try Launchd.corePlist(paths: paths).write(to: paths.corePlist, atomically: true, encoding: .utf8)
        log("写入 launchd 配置：\(paths.corePlist.path)")
        try Launchd.agentPlist(paths: paths).write(to: paths.agentPlist, atomically: true, encoding: .utf8)
        log("写入 launchd 配置：\(paths.agentPlist.path)")
    }

    func waitForCore(timeout: TimeInterval = Installer.coreStartTimeout) throws {
        let deadline = Date().addingTimeInterval(timeout)
        var lastLogged = -1
        log("等待 Core 在 \(paths.coreDiscovery.path) 写出端口并响应（上限 \(Int(timeout)) 秒）")
        while Date() < deadline {
            if let port = corePortFromDiscovery(), Shell.healthCheck(port: port) {
                log("Core 已在端口 \(port) 响应")
                return
            }
            let elapsed = Int(Date().timeIntervalSince(deadline.addingTimeInterval(-timeout)))
            if elapsed != lastLogged {
                lastLogged = elapsed
                // 每 5 秒写一行，既不刷屏，又能在日志里看到卡了多久。
                if elapsed == 0 || elapsed % 5 == 0 {
                    log("等待 Core 启动… \(elapsed)/\(Int(timeout)) 秒")
                }
                progress(0.84 + min(0.15, 0.15 * Double(elapsed) / timeout), .start)
            }
            Thread.sleep(forTimeInterval: 0.5)
        }
        throw InstallerError.verificationFailed(
            "Core 在 \(Int(timeout)) 秒内没有响应；查看 \(paths.logs.appendingPathComponent("core.log").path) 和 \(paths.coreDiscovery.path)"
        )
    }

    // MARK: - 停止与卸载

    func stopServices() throws {
        let coreOut = Launchd.bootout(label: Launchd.coreLabel, useLaunchctl: useLaunchctl)
        let agentOut = Launchd.bootout(label: Launchd.agentLabel, useLaunchctl: useLaunchctl)
        log("launchd bootout：Core \(coreOut ? "成功" : "未加载或无变化")，Agent \(agentOut ? "成功" : "未加载或无变化")")
        if let pid = pidFromDiscovery(paths.coreDiscovery) {
            log("结束旧 Core 进程：pid \(pid)")
            kill(pid, SIGTERM)
            Thread.sleep(forTimeInterval: 0.5)
        }
        if let pid = pidFromDiscovery(paths.agentDiscovery) {
            log("结束旧 Agent 进程：pid \(pid)")
            kill(pid, SIGTERM)
            Thread.sleep(forTimeInterval: 0.3)
        }
    }

    public func uninstall() throws {
        let fileManager = FileManager.default
        try stopServices()
        for plist in [paths.corePlist, paths.agentPlist] {
            try? fileManager.removeItem(at: plist)
        }
        try? fileManager.removeItem(at: paths.agentApp)
        try? fileManager.removeItem(at: paths.legacyAgentApp)
        try? fileManager.removeItem(at: paths.launcherApp)
        try? fileManager.removeItem(at: paths.cliShim)

        // 程序文件删掉，用户数据留下。
        for name in paths.programNames {
            try? fileManager.removeItem(at: paths.core.appendingPathComponent(name))
        }
        for discovery in [paths.coreDiscovery, paths.agentDiscovery] {
            try? fileManager.removeItem(at: discovery)
        }
        log("已卸载程序，数据保留在 \(paths.support.path)")
    }

    // MARK: - 状态

    public func status() -> InstallStatus {
        let fileManager = FileManager.default
        let discovery = Shell.readJSON(paths.coreDiscovery)
        let port = discovery?["port"] as? Int
        let corePid = discovery?["pid"] as? Int
        let agentPid = pidFromDiscovery(paths.agentDiscovery).map { Int($0) }

        var version: String?
        if fileManager.isExecutableFile(atPath: paths.coreBinary.path) {
            let result = Shell.run(paths.coreBinary.path, ["version"])
            if result.status == 0 {
                version = result.output.split(separator: " ").last.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            }
        }

        return InstallStatus(
            installed: fileManager.fileExists(atPath: paths.coreBinary.path),
            coreRunning: corePid.map(processAlive) ?? false,
            corePort: port,
            agentRunning: agentPid.map(processAlive) ?? false,
            coreVersion: version,
            payloadVersion: payloadVersion(),
            dataPath: paths.support.path
        )
    }

    func payloadVersion() -> String? {
        // 读构建时写下的版本文件：运行 payload 里的二进制会在 payload 里写日志，
        // 破坏安装器的签名封条。
        let url = payload.appendingPathComponent("core/VERSION")
        guard let text = try? String(contentsOf: url, encoding: .utf8) else { return nil }
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? nil : value
    }

    func corePortFromDiscovery() -> Int? {
        Shell.readJSON(paths.coreDiscovery)?["port"] as? Int
    }

    func pidFromDiscovery(_ url: URL) -> Int32? {
        guard let pid = Shell.readJSON(url)?["pid"] as? Int, pid > 0 else { return nil }
        return Int32(pid)
    }

    func processAlive(_ pid: Int) -> Bool {
        kill(Int32(pid), 0) == 0
    }
}
