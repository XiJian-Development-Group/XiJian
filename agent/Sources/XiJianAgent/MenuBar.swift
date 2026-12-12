import AppKit
import Foundation

/// 菜单栏常驻：一个图标、一份菜单，不打开窗口。
final class MenuBarController: NSObject {
    private var statusItem: NSStatusItem?
    private var timer: Timer?
    private let coreDiscovery = Paths.coreDiscovery
    private let openUI: () -> Void
    private let quit: () -> Void

    init(openUI: @escaping () -> Void, quit: @escaping () -> Void) {
        self.openUI = openUI
        self.quit = quit
        super.init()
        setUp()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            self?.refresh()
        }
    }

    private func setUp() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = item.button {
            button.image = NSImage(
                systemSymbolName: "bubble.left.and.bubble.right",
                accessibilityDescription: "隙间"
            )
            button.image?.isTemplate = true
            button.toolTip = "隙间"
        }
        statusItem = item
        rebuildMenu(coreRunning: false, corePort: nil)
    }

    private func rebuildMenu(coreRunning: Bool, corePort: Int?) {
        guard let item = statusItem else { return }
        let menu = NSMenu()

        let open = NSMenuItem(title: coreRunning ? "打开隙间" : "Core 未运行", action: #selector(handleOpen), keyEquivalent: "")
        open.target = self
        open.isEnabled = coreRunning
        menu.addItem(open)

        menu.addItem(.separator())

        let permissions = Permissions.snapshot()
        let accessibility = NSMenuItem(
            title: "辅助功能：\(permissions["accessibility"] as? Bool == true ? "已授权" : "未授权")",
            action: #selector(openAccessibility), keyEquivalent: ""
        )
        accessibility.target = self
        menu.addItem(accessibility)

        let screen = NSMenuItem(
            title: "屏幕录制：\(permissions["screen_recording"] as? Bool == true ? "已授权" : "未授权")",
            action: #selector(openScreenRecording), keyEquivalent: ""
        )
        screen.target = self
        menu.addItem(screen)

        let notifications = NSMenuItem(title: "通知设置…", action: #selector(openNotifications), keyEquivalent: "")
        notifications.target = self
        menu.addItem(notifications)

        menu.addItem(.separator())
        let about = NSMenuItem(title: "隙间 Agent \(Paths.agentVersion)", action: nil, keyEquivalent: "")
        about.isEnabled = false
        menu.addItem(about)

        let quitItem = NSMenuItem(title: "退出 Agent", action: #selector(handleQuit), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        item.menu = menu
        if let button = item.button {
            button.appearsDisabled = !coreRunning
        }
    }

    private func refresh() {
        let info = Paths.readJSON(coreDiscovery)
        let port = info?["port"] as? Int
        var running = false
        if let port {
            running = Paths.healthCheck(port: port)
        }
        rebuildMenu(coreRunning: running, corePort: port)
        lastOpenPort = running ? port : lastOpenPort
    }

    private var lastOpenPort: Int?

    @objc private func handleOpen() {
        if let port = lastOpenPort, let url = URL(string: "http://127.0.0.1:\(port)/") {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func openAccessibility() {
        Permissions.openSettings(for: "accessibility")
    }

    @objc private func openScreenRecording() {
        Permissions.openSettings(for: "screen")
    }

    @objc private func openNotifications() {
        Permissions.openSettings(for: "notifications")
    }

    @objc private func handleQuit() {
        quit()
    }
}

enum Paths {
    /// 版本来自构建时写入的 Info.plist，不在代码里写死。
    static var agentVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "dev"
    }

    static var supportDirectory: URL {
        // 与 Core 一致：设置 XIJIAN_DATA_DIR 时跟随，便于测试隔离。
        if let override = ProcessInfo.processInfo.environment["XIJIAN_DATA_DIR"], !override.isEmpty {
            let data = URL(fileURLWithPath: override)
            // Core 的 tmp 目录是 <数据目录的父目录>/tmp。
            return data.deletingLastPathComponent()
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/XiJian", isDirectory: true)
    }

    static var tmpDirectory: URL {
        supportDirectory.appendingPathComponent("tmp", isDirectory: true)
    }

    static var coreDiscovery: URL { tmpDirectory.appendingPathComponent("xijian_core.json") }
    static var agentDiscovery: URL { tmpDirectory.appendingPathComponent("xijian_agent.json") }
    static var defaultTokenFile: URL { tmpDirectory.appendingPathComponent("xijian.token") }

    static func readJSON(_ url: URL) -> [String: Any]? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    static func healthCheck(port: Int, timeout: TimeInterval = 0.6) -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(port)/healthz") else { return false }
        var request = URLRequest(url: url)
        request.timeoutInterval = timeout
        let semaphore = DispatchSemaphore(value: 0)
        var ok = false
        let task = URLSession.shared.dataTask(with: request) { _, response, _ in
            if let http = response as? HTTPURLResponse, http.statusCode == 200 { ok = true }
            semaphore.signal()
        }
        task.resume()
        _ = semaphore.wait(timeout: .now() + timeout + 0.4)
        return ok
    }

    static func writeDiscovery(port: UInt16) {
        let payload: [String: Any] = [
            "pid": ProcessInfo.processInfo.processIdentifier,
            "port": Int(port),
            "version": agentVersion,
            "started_at": Int(Date().timeIntervalSince1970),
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: payload) else { return }
        try? FileManager.default.createDirectory(at: tmpDirectory, withIntermediateDirectories: true)
        try? data.write(to: agentDiscovery)
    }

    static func removeDiscovery() {
        try? FileManager.default.removeItem(at: agentDiscovery)
    }
}
