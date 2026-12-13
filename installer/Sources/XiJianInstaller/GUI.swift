import AppKit
import Foundation
import InstallerCore

/// 图形界面：一个窗口、三个动作、一段日志。逻辑全在 InstallerCore 里，
/// 这里只负责把结果写到屏幕上。
final class InstallerWindowController: NSObject, NSApplicationDelegate {
    private var window: NSWindow!
    private var statusLabel: NSTextField!
    private var stepLabel: NSTextField!
    private var logView: NSTextView!
    private var stepBar: StepBarView!
    private var installButton: NSButton!
    private var uninstallButton: NSButton!
    private var openButton: NSButton!
    private var logPathLabel: NSTextField!
    /// 进度条只前进不后退：重试时停在失败的位置，日志说明正在重试。
    private var installFloor = 0.0
    private let logTimeFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss"
        return formatter
    }()

    private let paths = InstallPaths()
    private lazy var payload: URL = {
        if let resource = Bundle.main.resourceURL?.appendingPathComponent("Payload") {
            return resource
        }
        return URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent("Payload")
    }()

    private var installerLogURL: URL {
        paths.logs.appendingPathComponent("installer.log")
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        buildWindow()
        loadExistingLog()
        appendLog("—— 安装器启动 ——")
        appendLog("安装日志同时写入 \(installerLogURL.path)")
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
            contentRect: NSRect(x: 0, y: 0, width: 760, height: 600),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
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

        stepLabel = NSTextField(labelWithString: "")
        stepLabel.font = .systemFont(ofSize: 11.5)
        stepLabel.textColor = .secondaryLabelColor
        stepLabel.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(stepLabel)

        stepBar = StepBarView()
        stepBar.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(stepBar)

        installButton = NSButton(title: "安装 / 更新", target: self, action: #selector(installTapped))
        uninstallButton = NSButton(title: "卸载", target: self, action: #selector(uninstallTapped))
        openButton = NSButton(title: "打开隙间", target: self, action: #selector(openTapped))
        for button in [installButton, uninstallButton, openButton] {
            button!.translatesAutoresizingMaskIntoConstraints = false
            content.addSubview(button!)
        }

        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        scroll.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(scroll)

        logView = NSTextView()
        logView.isEditable = false
        logView.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
        logView.textContainerInset = NSSize(width: 6, height: 6)
        // NSTextView 作为 NSScrollView 的 documentView 必须有初始 frame，
        // 并且跟随滚动视图宽度；否则日志区是空白的，只有一条边框。
        logView.frame = NSRect(x: 0, y: 0, width: 700, height: 300)
        logView.autoresizingMask = [.width]
        logView.isVerticallyResizable = true
        logView.isHorizontallyResizable = false
        logView.minSize = NSSize(width: 0, height: 0)
        logView.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        logView.textContainer?.widthTracksTextView = true
        logView.textContainer?.heightTracksTextView = false
        logView.textContainer?.containerSize = NSSize(width: 700, height: CGFloat.greatestFiniteMagnitude)
        scroll.documentView = logView

        logPathLabel = NSTextField(labelWithString: "安装日志同时写入 \(installerLogURL.path)")
        logPathLabel.font = .systemFont(ofSize: 10.5)
        logPathLabel.textColor = .tertiaryLabelColor
        logPathLabel.lineBreakMode = .byTruncatingMiddle
        logPathLabel.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(logPathLabel)

        let buttons = NSStackView(views: [installButton, uninstallButton, openButton])
        buttons.orientation = .horizontal
        buttons.spacing = 10
        buttons.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(buttons)

        NSLayoutConstraint.activate([
            statusLabel.topAnchor.constraint(equalTo: content.topAnchor, constant: 16),
            statusLabel.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 20),
            statusLabel.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -20),

            stepBar.topAnchor.constraint(equalTo: statusLabel.bottomAnchor, constant: 10),
            stepBar.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 16),
            stepBar.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -16),
            stepBar.heightAnchor.constraint(equalToConstant: 52),

            stepLabel.topAnchor.constraint(equalTo: stepBar.bottomAnchor, constant: 2),
            stepLabel.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 20),
            stepLabel.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -20),

            buttons.topAnchor.constraint(equalTo: stepLabel.bottomAnchor, constant: 10),
            buttons.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 20),

            scroll.topAnchor.constraint(equalTo: buttons.bottomAnchor, constant: 12),
            scroll.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 20),
            scroll.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -20),
            scroll.bottomAnchor.constraint(equalTo: logPathLabel.topAnchor, constant: -6),

            logPathLabel.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 20),
            logPathLabel.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -20),
            logPathLabel.bottomAnchor.constraint(equalTo: content.bottomAnchor, constant: -8),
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
        let stamped = "\(logTimeFormatter.string(from: Date())) \(line)"
        writeLogLine(stamped)
        DispatchQueue.main.async {
            let attributes: [NSAttributedString.Key: Any] = [
                .font: NSFont.monospacedSystemFont(ofSize: 11, weight: .regular),
                .foregroundColor: NSColor.labelColor,
            ]
            self.logView.textStorage?.append(
                NSAttributedString(string: stamped + "\n", attributes: attributes)
            )
            self.logView.scrollToEndOfDocument(nil)
        }
    }

    /// 把日志追加到磁盘文件；UI 空白或窗口被关掉时，文件仍然留下完整记录。
    private func writeLogLine(_ line: String) {
        let fileManager = FileManager.default
        try? fileManager.createDirectory(
            at: installerLogURL.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        if !fileManager.fileExists(atPath: installerLogURL.path) {
            fileManager.createFile(atPath: installerLogURL.path, contents: nil)
        }
        guard let handle = try? FileHandle(forWritingTo: installerLogURL) else { return }
        defer { try? handle.close() }
        handle.seekToEndOfFile()
        handle.write(Data((line + "\n").utf8))
    }

    /// 打开窗口时先显示上一次会话的日志尾巴，用户能看到上次做到哪一步。
    private func loadExistingLog() {
        guard let content = try? String(contentsOf: installerLogURL, encoding: .utf8) else { return }
        let lines = content.split(separator: "\n", omittingEmptySubsequences: false).suffix(300)
        logView.string = lines.joined(separator: "\n") + "\n"
        logView.scrollToEndOfDocument(nil)
    }

    private func setBusy(_ busy: Bool) {
        installButton.isEnabled = !busy
        uninstallButton.isEnabled = !busy
        openButton.isEnabled = !busy
        if busy {
            installFloor = 0
            stepBar.progress = 0
            stepBar.currentStage = nil
            stepLabel.stringValue = ""
        }
    }

    private func reportProgress(_ value: Double, _ stage: InstallStage) {
        let previous = installFloor
        let shown = max(value, previous)
        installFloor = shown
        let retrying = value + 0.0001 < previous
        DispatchQueue.main.async {
            self.stepBar.progress = shown
            self.stepBar.currentStage = stage
            self.statusLabel.stringValue = stage == .done ? "安装完成" : (retrying ? "正在安装 · 重试中" : "正在安装")
            if retrying {
                self.stepLabel.stringValue = "正在重试 · 重新执行「\(stage.title)」· 进度保持在 \(Int(shown * 100))%"
            } else {
                self.stepLabel.stringValue = "第 \(stage.number)/\(InstallStage.total) 步 · \(stage.title) · \(Int(shown * 100))%"
            }
        }
    }

    @objc private func installTapped() {
        setBusy(true)
        appendLog("—— 开始安装 ——")
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "未知"
        appendLog("安装器版本：\(version)")
        appendLog("安装包：\(payload.path)")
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
                self.appendLog("完整日志：\(self.installerLogURL.path)")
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
        stepLabel.stringValue = "正在卸载"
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


/// 以步骤为节点的进度条：每个节点对应 InstallStage，填色表示已经走过。
final class StepBarView: NSView {
    var progress: Double = 0 { didSet { needsDisplay = true } }
    var currentStage: InstallStage? { didSet { needsDisplay = true } }

    private let nodeRadius: CGFloat = 7

    override var isFlipped: Bool { true }
    override var intrinsicContentSize: NSSize { NSSize(width: NSView.noIntrinsicMetric, height: 52) }

    override func draw(_ dirtyRect: NSRect) {
        let left = nodeRadius + 14
        let right = bounds.width - nodeRadius - 14
        let width = max(1, right - left)
        let trackY = nodeRadius + 8

        NSColor.separatorColor.withAlphaComponent(0.6).setFill()
        NSBezierPath(
            roundedRect: NSRect(x: left, y: trackY - 3, width: width, height: 6),
            xRadius: 3, yRadius: 3
        ).fill()

        let filled = width * max(0, min(1, progress))
        if filled > 0 {
            NSColor.controlAccentColor.setFill()
            NSBezierPath(
                roundedRect: NSRect(x: left, y: trackY - 3, width: filled, height: 6),
                xRadius: 3, yRadius: 3
            ).fill()
        }

        for stage in InstallStage.allCases {
            let x = left + width * stage.startFraction
            let done = progress + 0.0001 >= stage.startFraction
            let current = currentStage == stage
            let rect = NSRect(
                x: x - nodeRadius, y: trackY - nodeRadius,
                width: nodeRadius * 2, height: nodeRadius * 2
            )
            let circle = NSBezierPath(ovalIn: rect)
            if done {
                NSColor.controlAccentColor.setFill()
            } else {
                NSColor.windowBackgroundColor.setFill()
            }
            circle.fill()
            if !done {
                NSColor.separatorColor.setStroke()
                circle.lineWidth = 1.5
                circle.stroke()
            }
            if current {
                NSColor.controlAccentColor.withAlphaComponent(0.28).setStroke()
                let ring = NSBezierPath(ovalIn: rect.insetBy(dx: -4, dy: -4))
                ring.lineWidth = 2
                ring.stroke()
            }

            let attributes: [NSAttributedString.Key: Any] = [
                .font: NSFont.systemFont(ofSize: 9.5, weight: current ? .semibold : .regular),
                .foregroundColor: done ? NSColor.labelColor : NSColor.secondaryLabelColor,
            ]
            let text = stage.shortTitle as NSString
            let size = text.size(withAttributes: attributes)
            var textX = x - size.width / 2
            textX = min(max(2, textX), bounds.width - size.width - 2)
            text.draw(
                at: NSPoint(x: textX, y: trackY + nodeRadius + 7),
                withAttributes: attributes
            )
        }
    }
}
