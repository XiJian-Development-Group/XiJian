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
    public var progress: (Double, String) -> Void

    public init(
        paths: InstallPaths,
        payload: URL,
        useLaunchctl: Bool = true,
        log: @escaping (String) -> Void = { _ in },
        progress: @escaping (Double, String) -> Void = { _, _ in }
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
        }
    }

    // MARK: - 安装

    /// 失败后自动重试一次；两次都失败则抛最后一次的错误。
    public func installWithRetry() throws {
        var lastError: Error?
        for attempt in 1...2 {
            do {
                log(attempt == 1 ? "开始安装" : "第一次安装失败，重试一次")
                try install()
                return
            } catch {
                lastError = error
                log("第 \(attempt) 次安装失败：\(error.localizedDescription)")
                if attempt == 1 { Thread.sleep(forTimeInterval: 1.0) }
            }
        }
        throw lastError ?? InstallerError.verificationFailed("未知错误")
    }

    public func install() throws {
        let fileManager = FileManager.default
        progress(0.0, "校验安装包")
        log("校验安装包")
        try validatePayload()

        let hadPreviousInstall = fileManager.fileExists(atPath: paths.coreBinary.path)
        progress(0.04, "停止正在运行的旧版本")
        log("停止正在运行的旧版本")
        try stopServices()

        for directory in [paths.support, paths.core, paths.tmp, paths.logs, paths.launchAgents, paths.applications, paths.binDirectory] {
            try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)
        }

        progress(0.10, "备份旧版本")
        let backup = try backupProgramFiles()
        log(backup.map { "旧版本已备份到 \($0.path)" } ?? "没有旧版本需要备份")

        do {
            progress(0.20, "复制 Core")
            log("复制 Core（约 \(payloadSizeMB()) MB）")
            try copyProgramFiles()
            progress(0.62, "安装 Agent 与快捷入口")
            log("安装 Agent 与快捷入口")
            try copyApps()
            removeLegacyAgent()
            progress(0.72, "写入命令行入口")
            try writeShim()
            progress(0.78, "写入 launchd 配置")
            try writePlists()
        } catch {
            log("写入失败，回滚到旧版本")
            try rollback(from: backup, hadPreviousInstall: hadPreviousInstall)
            throw error
        }

        if useLaunchctl {
            progress(0.84, "启动 Core 与 Agent")
            log("向 launchd 注册并启动")
            let coreStarted = Launchd.bootstrap(plist: paths.corePlist, useLaunchctl: true)
            let agentStarted = Launchd.bootstrap(plist: paths.agentPlist, useLaunchctl: true)
            if !coreStarted { log("注意：launchd 没有接受 Core，稍后查看 \(paths.logs.path)") }
            if !agentStarted { log("注意：launchd 没有接受 Agent") }
            try waitForCore()
        }

        progress(1.0, "完成")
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
        for name in paths.programNames {
            let source = payload.appendingPathComponent("core/\(name)")
            let destination = paths.core.appendingPathComponent(name)
            try? fileManager.removeItem(at: destination)
            // ditto 处理大量小文件比 FileManager 逐个复制快得多。
            if Shell.ditto(source, destination) { continue }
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
        for (source, destination) in pairs {
            try? fileManager.removeItem(at: destination)
            if Shell.ditto(payload.appendingPathComponent(source), destination) { continue }
            do {
                try fileManager.copyItem(at: payload.appendingPathComponent(source), to: destination)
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
    }

    func writePlists() throws {
        try Launchd.corePlist(paths: paths).write(to: paths.corePlist, atomically: true, encoding: .utf8)
        try Launchd.agentPlist(paths: paths).write(to: paths.agentPlist, atomically: true, encoding: .utf8)
    }

    func waitForCore(timeout: TimeInterval = 20) throws {
        let deadline = Date().addingTimeInterval(timeout)
        var lastLogged = -1
        while Date() < deadline {
            if let port = corePortFromDiscovery(), Shell.healthCheck(port: port) {
                log("Core 已在端口 \(port) 响应")
                return
            }
            let elapsed = Int(Date().timeIntervalSince(deadline.addingTimeInterval(-timeout)))
            if elapsed != lastLogged {
                lastLogged = elapsed
                log("等待 Core 启动… \(elapsed) 秒")
            }
            Thread.sleep(forTimeInterval: 0.5)
        }
        throw InstallerError.verificationFailed("Core 在 \(Int(timeout)) 秒内没有响应，查看 \(paths.logs.appendingPathComponent("core.log").path)")
    }

    // MARK: - 停止与卸载

    func stopServices() throws {
        _ = Launchd.bootout(label: Launchd.coreLabel, useLaunchctl: useLaunchctl)
        _ = Launchd.bootout(label: Launchd.agentLabel, useLaunchctl: useLaunchctl)
        if let pid = pidFromDiscovery(paths.coreDiscovery) {
            kill(pid, SIGTERM)
            Thread.sleep(forTimeInterval: 0.5)
        }
        if let pid = pidFromDiscovery(paths.agentDiscovery) {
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
