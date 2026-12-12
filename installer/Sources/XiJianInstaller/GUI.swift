import AppKit
import Foundation
import InstallerCore

/// 图形界面：一个窗口、三个动作、一段日志。逻辑全在 InstallerCore 里，
/// 这里只负责把结果写到屏幕上。
final class InstallerWindowController: NSObject, NSApplicationDelegate {
    private var window: NSWindow!
    private var statusLabel: NSTextField!
    private var logView: NSTextView!
    private var spinner: NSProgressIndicator!
    private var installButton: NSButton!
    private var uninstallButton: NSButton!
    private var openButton: NSButton!

    private let paths = InstallPaths()
    private lazy var payload: URL = {
        if let resource = Bundle.main.resourceURL?.appendingPathComponent("Payload") {
            return resource
        }
        return URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent("Payload")
    }()

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        buildWindow()
        refreshStatus()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    private func buildMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)

        let appMenu = NSMenu()
        let about = NSMenuItem(
            title: "关于隙间安装器",
            action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)),
            keyEquivalent: ""
        )
        about.target = NSApp
        appMenu.addItem(about)
        appMenu.addItem(.separator())
        let quit = NSMenuItem(
            title: "退出隙间安装器",
            action: #selector(NSApplication.terminate(_:)),
            keyEquivalent: "q"
        )
        quit.target = NSApp
        appMenu.addItem(quit)
        appMenuItem.submenu = appMenu

        // 编辑菜单让输入框里的 ⌘C/⌘V 正常工作。
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        NSApp.mainMenu = mainMenu
    }

    private func buildWindow() {
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 640, height: 460),
            styleMask: [.titled, .closable, .miniaturizable],
            backing: .buffered,
            defer: false
        )
        window.title = "隙间安装器"
        window.center()

        let content = NSView(frame: window.contentRect(forFrameRect: window.frame))

        statusLabel = NSTextField(labelWithString: "正在读取状态…")
        statusLabel.font = .systemFont(ofSize: 13)
        statusLabel.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(statusLabel)

        installButton = NSButton(title: "安装 / 更新", target: self, action: #selector(installTapped))
        uninstallButton = NSButton(title: "卸载", target: self, action: #selector(uninstallTapped))
        openButton = NSButton(title: "打开隙间", target: self, action: #selector(openTapped))
        for button in [installButton, uninstallButton, openButton] {
            button!.translatesAutoresizingMaskIntoConstraints = false
            content.addSubview(button!)
        }

        spinner = NSProgressIndicator()
        spinner.style = .bar
        spinner.isIndeterminate = false
        spinner.minValue = 0
        spinner.maxValue = 1
        spinner.doubleValue = 0
        spinner.isHidden = true
        spinner.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(spinner)

        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        scroll.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(scroll)

        logView = NSTextView()
        logView.isEditable = false
        logView.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
        logView.textContainerInset = NSSize(width: 6, height: 6)
        scroll.documentView = logView

        let buttons = NSStackView(views: [installButton, uninstallButton, openButton, spinner])
        buttons.orientation = .horizontal
        buttons.spacing = 10
        buttons.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(buttons)

        NSLayoutConstraint.activate([
            statusLabel.topAnchor.constraint(equalTo: content.topAnchor, constant: 16),
            statusLabel.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 20),
            statusLabel.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -20),

            buttons.topAnchor.constraint(equalTo: statusLabel.bottomAnchor, constant: 12),
            buttons.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 20),

            scroll.topAnchor.constraint(equalTo: buttons.bottomAnchor, constant: 12),
            scroll.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 20),
            scroll.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -20),
            scroll.bottomAnchor.constraint(equalTo: content.bottomAnchor, constant: -20),
        ])

        window.contentView = content
    }

    private func refreshStatus() {
        let installer = Installer(paths: paths, payload: payload, useLaunchctl: true, log: { _ in })
        let status = installer.status()
        var parts = [status.installed ? "已安装" : "未安装"]
        if let version = status.coreVersion { parts.append("Core \(version)") }
        parts.append(status.coreRunning ? "运行中" : "未运行")
        if let port = status.corePort, status.coreRunning { parts.append("端口 \(port)") }
        statusLabel.stringValue = parts.joined(separator: " · ")
        openButton.isEnabled = status.coreRunning
    }

    private func appendLog(_ line: String) {
        DispatchQueue.main.async {
            self.logView.string += line + "\n"
            self.logView.scrollToEndOfDocument(nil)
        }
    }

    private func setBusy(_ busy: Bool) {
        installButton.isEnabled = !busy
        uninstallButton.isEnabled = !busy
        openButton.isEnabled = !busy
        spinner.isHidden = !busy
        if busy { spinner.doubleValue = 0 }
    }

    private func reportProgress(_ value: Double, _ step: String) {
        DispatchQueue.main.async {
            self.spinner.doubleValue = value
            self.statusLabel.stringValue = "\(step) · \(Int(value * 100))%"
        }
    }

    @objc private func installTapped() {
        setBusy(true)
        appendLog("—— 开始安装 ——")
        let installer = Installer(
            paths: paths,
            payload: payload,
            useLaunchctl: true,
            log: { [weak self] in self?.appendLog($0) },
            progress: { [weak self] value, step in self?.reportProgress(value, step) }
        )
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                try installer.installWithRetry()
                self.appendLog("安装完成")
            } catch {
                self.appendLog("安装失败：\(error.localizedDescription)")
            }
            DispatchQueue.main.async {
                self.setBusy(false)
                self.refreshStatus()
            }
        }
    }

    @objc private func uninstallTapped() {
        let alert = NSAlert()
        alert.messageText = "卸载隙间？"
        alert.informativeText = "程序会移除，聊天记录、角色与记忆保留在原处。"
        alert.addButton(withTitle: "卸载")
        alert.addButton(withTitle: "取消")
        guard alert.runModal() == .alertFirstButtonReturn else { return }

        setBusy(true)
        appendLog("—— 开始卸载 ——")
        let installer = Installer(paths: paths, payload: payload, useLaunchctl: true, log: { [weak self] in self?.appendLog($0) })
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                try installer.uninstall()
            } catch {
                self.appendLog("卸载失败：\(error.localizedDescription)")
            }
            DispatchQueue.main.async {
                self.setBusy(false)
                self.refreshStatus()
            }
        }
    }

    @objc private func openTapped() {
        guard
            let data = try? Data(contentsOf: paths.coreDiscovery),
            let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            let port = object["port"] as? Int,
            let url = URL(string: "http://127.0.0.1:\(port)/")
        else {
            appendLog("Core 没有运行，找不到地址")
            return
        }
        NSWorkspace.shared.open(url)
    }
}
