import XCTest
@testable import InstallerCore

final class InstallerTests: XCTestCase {
    var root: URL!
    var payload: URL!

    override func setUpWithError() throws {
        root = FileManager.default.temporaryDirectory
            .appendingPathComponent("xijian-installer-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        payload = root.appendingPathComponent("Payload", isDirectory: true)
        try makePayload(at: payload)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: root)
    }

    private func makePayload(at base: URL) throws {
        let fileManager = FileManager.default
        func write(_ relative: String, _ content: String, executable: Bool = false) throws {
            let url = base.appendingPathComponent(relative)
            try fileManager.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try content.write(to: url, atomically: true, encoding: .utf8)
            if executable {
                try fileManager.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path)
            }
        }
        try write("core/xijian-api", "#!/bin/sh\necho xijian 9.9.9\n", executable: true)
        try write("core/_internal/base_library.zip", "zip")
        try write("core/webui/index.html", "<html>new</html>")
        try write("core/VERSION", "9.9.9\n")
        try write("agent/隙间 Agent.app/Contents/MacOS/XiJianAgent", "binary")
        try write("launcher/隙间.app/Contents/MacOS/XiJianLauncher", "binary")
        try write("bin/xijian", "#!/bin/sh\n", executable: true)
    }

    private func installer(rootOverride: URL? = nil) -> Installer {
        Installer(
            paths: InstallPaths(root: rootOverride ?? root),
            payload: payload,
            useLaunchctl: false
        )
    }

    func testInstallCreatesLayout() throws {
        try installer().install()
        let paths = InstallPaths(root: root)
        let fileManager = FileManager.default

        XCTAssertTrue(fileManager.isExecutableFile(atPath: paths.coreBinary.path))
        XCTAssertTrue(fileManager.fileExists(atPath: paths.coreWebUI.appendingPathComponent("index.html").path))
        XCTAssertTrue(fileManager.fileExists(atPath: paths.agentApp.path))
        XCTAssertTrue(fileManager.fileExists(atPath: paths.launcherApp.path))
        XCTAssertTrue(fileManager.fileExists(atPath: paths.core.appendingPathComponent("VERSION").path))

        let shim = try String(contentsOf: paths.cliShim, encoding: .utf8)
        XCTAssertTrue(shim.contains(paths.coreBinary.path))

        let plist = try String(contentsOf: paths.corePlist, encoding: .utf8)
        XCTAssertTrue(plist.contains("com.skyc8266.xijian.core"))
        XCTAssertTrue(plist.contains(paths.coreBinary.path))

        let status = installer().status()
        XCTAssertTrue(status.installed)
        XCTAssertEqual(status.coreVersion, "9.9.9")
        XCTAssertEqual(status.payloadVersion, "9.9.9")
    }

    func testAgentLivesInsideCore() throws {
        let fileManager = FileManager.default
        let legacy = InstallPaths(root: root).applications.appendingPathComponent("隙间 Agent.app")
        try fileManager.createDirectory(at: legacy, withIntermediateDirectories: true)

        try installer().install()

        let paths = InstallPaths(root: root)
        XCTAssertTrue(fileManager.fileExists(atPath: paths.agentApp.path))
        XCTAssertEqual(paths.agentApp.deletingLastPathComponent().lastPathComponent, "Core")
        XCTAssertFalse(fileManager.fileExists(atPath: legacy.path))
        let plist = try String(contentsOf: paths.agentPlist, encoding: .utf8)
        XCTAssertTrue(plist.contains(paths.agentApp.path))
    }

    func testInstallPreservesUserData() throws {
        let paths = InstallPaths(root: root)
        let fileManager = FileManager.default
        try fileManager.createDirectory(at: paths.core, withIntermediateDirectories: true)
        try "port = 18500\n".write(to: paths.core.appendingPathComponent("config.toml"), atomically: true, encoding: .utf8)
        try fileManager.createDirectory(at: paths.core.appendingPathComponent("models"), withIntermediateDirectories: true)
        try "weights".write(to: paths.core.appendingPathComponent("models/x.bin"), atomically: true, encoding: .utf8)
        try "db".write(to: paths.core.appendingPathComponent("xijian.db"), atomically: true, encoding: .utf8)

        try installer().install()

        XCTAssertEqual(
            try String(contentsOf: paths.core.appendingPathComponent("config.toml"), encoding: .utf8),
            "port = 18500\n"
        )
        XCTAssertTrue(fileManager.fileExists(atPath: paths.core.appendingPathComponent("models/x.bin").path))
        XCTAssertTrue(fileManager.fileExists(atPath: paths.core.appendingPathComponent("xijian.db").path))
    }

    func testReinstallBacksUpOldProgramFiles() throws {
        try installer().install()
        let paths = InstallPaths(root: root)
        try "<html>old</html>".write(
            to: paths.coreWebUI.appendingPathComponent("index.html"),
            atomically: true,
            encoding: .utf8
        )

        try installer().install()

        let backups = try FileManager.default.contentsOfDirectory(atPath: paths.backups.path)
        XCTAssertEqual(backups.count, 1)
        let backup = paths.backups.appendingPathComponent(backups[0])
        let oldHTML = try String(
            contentsOf: backup.appendingPathComponent("webui/index.html"),
            encoding: .utf8
        )
        XCTAssertEqual(oldHTML, "<html>old</html>")
        let current = try String(
            contentsOf: paths.coreWebUI.appendingPathComponent("index.html"),
            encoding: .utf8
        )
        XCTAssertEqual(current, "<html>new</html>")
    }

    func testUninstallKeepsData() throws {
        let paths = InstallPaths(root: root)
        try FileManager.default.createDirectory(at: paths.core, withIntermediateDirectories: true)
        try "keep".write(to: paths.core.appendingPathComponent("config.toml"), atomically: true, encoding: .utf8)
        try installer().install()

        try installer().uninstall()

        XCTAssertFalse(FileManager.default.fileExists(atPath: paths.coreBinary.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: paths.cliShim.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: paths.corePlist.path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: paths.core.appendingPathComponent("config.toml").path))
    }

    func testRollbackRestoresBackup() throws {
        try installer().install()
        let paths = InstallPaths(root: root)
        // backupProgramFiles 已经把旧程序文件移走，目录里本来就没有 webui。
        let backup = try XCTUnwrap(installer().backupProgramFiles())
        XCTAssertFalse(FileManager.default.fileExists(atPath: paths.coreWebUI.path))

        try installer().rollback(from: backup, hadPreviousInstall: true)

        XCTAssertTrue(FileManager.default.fileExists(atPath: paths.coreWebUI.appendingPathComponent("index.html").path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: paths.coreBinary.path))
    }

    func testPlistEscapesAmpersand() {
        let tricky = InstallPaths(root: URL(fileURLWithPath: "/tmp/a&b"))
        let plist = Launchd.corePlist(paths: tricky)
        XCTAssertTrue(plist.contains("/tmp/a&amp;b"))
        XCTAssertFalse(plist.contains("/tmp/a&b/"))
    }

    func testInstallStagesAreOrderedAndComplete() {
        let stages = InstallStage.allCases
        XCTAssertEqual(stages.count, 9)
        XCTAssertEqual(stages.first, .validate)
        XCTAssertEqual(stages.last, .done)
        var previous = -1.0
        for stage in stages {
            XCTAssertGreaterThan(stage.startFraction, previous)
            previous = stage.startFraction
            XCTAssertFalse(stage.title.isEmpty)
            XCTAssertFalse(stage.shortTitle.isEmpty)
        }
        XCTAssertEqual(InstallStage.done.startFraction, 1.0)
        XCTAssertEqual(InstallStage.validate.number, 1)
        XCTAssertEqual(InstallStage.done.number, InstallStage.total)
    }

    func testCoreStartWaitAllowsSlowFirstLaunch() {
        // 首装首次启动可能超过 20 秒；20 秒会误判失败并让整轮安装重来。
        XCTAssertEqual(Installer.coreStartTimeout, 90)
        XCTAssertEqual(installer().attempt, 1)
    }

    func testOnlyVerificationFailuresAreRetried() {
        let inst = installer()
        XCTAssertTrue(inst.isRetryable(InstallerError.verificationFailed("Core 没响应")))
        XCTAssertFalse(inst.isRetryable(InstallerError.missingPayload("core/xijian-api")))
    }

    func testInstallLogsEveryWrittenPath() throws {
        var lines: [String] = []
        let inst = Installer(
            paths: InstallPaths(root: root),
            payload: payload,
            useLaunchctl: false,
            log: { lines.append($0) }
        )
        try inst.install()
        let paths = InstallPaths(root: root)
        XCTAssertTrue(
            lines.contains { $0.contains("复制") && $0.contains(paths.coreBinary.path) },
            "日志里要能看到 Core 可执行文件写到了哪里：\(lines)"
        )
        XCTAssertTrue(
            lines.contains { $0.contains("写入 launchd 配置") && $0.contains(paths.corePlist.path) },
            "日志里要能看到 plist 写到了哪里：\(lines)"
        )
        XCTAssertTrue(lines.contains { $0.contains("写入命令行入口") && $0.contains(paths.cliShim.path) })
    }
}
