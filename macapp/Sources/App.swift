import SwiftUI
import XiJianKit
import UserNotifications

@main
struct XiJianApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var appDelegate

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environment(CoreManager.shared)
                .environment(ThemeSettings.shared)
                .environment(AppViewModel.shared)
                .environment(UserProfileSettings.shared)
                .environment(BackgroundSettings.shared)
        }
        .windowStyle(.hiddenTitleBar)
        .windowToolbarStyle(.unified)
        .defaultSize(width: 960, height: 640)
        .commands {
            // 仅替换「新建窗口」菜单；保留系统默认的退出菜单与 Cmd+Q 快捷键
            //（AppDelegate 的 applicationShouldTerminate 负责停止 Core 子进程）。
            CommandGroup(replacing: .newItem) {}
            // U13：常用操作加 Cmd 快捷键（主窗口内可直接 ⌘R 重启 Core）
            CommandMenu(loc("XiJian")) {
                Button(loc("重启 Core")) {
                    Task { await CoreManager.shared.restartCore() }
                }
                .keyboardShortcut("r", modifiers: .command)

                Button(loc("查看日志")) {
                    AppDelegate.showLogsAction()
                }
                .keyboardShortcut("l", modifiers: .command)
            }
        }
    }
}

@MainActor
class AppDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    var statusItem: NSStatusItem?
    var coreManager = CoreManager.shared

    func applicationDidFinishLaunching(_ notification: Notification) {
        // A7：注册通知类别（接受 / 拒绝）并接管通知点击
        registerInitiatedNotificationCategory()

        // A5.2：应急快捷键 ⌃⌥⌘Q（冻结 → 选择清理并恢复 / 保持冻结）
        SafetyStopHotkey.shared.install {
            SafetyStopFlow.run()
        }

        // B：Touch Bar（仅带 Touch Bar 的机型可见）
        AppDelegateBridge.logHandler = { AppDelegate.showLogsAction() }
        NotificationCenter.default.addObserver(
            forName: NSWindow.didBecomeKeyNotification, object: nil, queue: .main
        ) { note in
            if let window = note.object as? NSWindow {
                TouchBarController.shared.attach(to: window)
            }
        }
        NotificationCenter.default.addObserver(
            forName: NSApplication.didUpdateNotification, object: nil, queue: .main
        ) { _ in
            TouchBarController.shared.refresh()
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
            if let window = NSApp.windows.first(where: { $0.isVisible }) ?? NSApp.windows.first {
                TouchBarController.shared.attach(to: window)
            }
        }

        // Set up menu bar item
        setupStatusItem()

        // 恢复用户已开启的后台活动（防 App Nap）；引导完成时会同步一次，
        // 这里兜底保证 App 重启后开关状态依然生效
        AppPermissions.shared.syncBackgroundActivity(UserProfileSettings.shared.backgroundActivityEnabled)

        // Start Core on launch
        Task {
            await coreManager.startCore()
            attachInitiatedCenter()
            attachDesktopCenter()
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        // 应用退出时同步停止 Core 子进程（异步任务不会等待）
        DesktopActionExecutor.shared.detach()
        DesktopPetCenter.shared.detach()
        coreManager.stopCoreSync()
        AppPermissions.shared.stopBackgroundActivity()
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        coreManager.stopCoreSync()
        AppPermissions.shared.stopBackgroundActivity()
        return .terminateNow
    }

    func setupStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)

        if let button = statusItem?.button {
            button.image = NSImage(systemSymbolName: "bubble.left.and.bubble.right.fill", accessibilityDescription: "XiJian")
            button.image?.isTemplate = true
        }

        let menu = NSMenu()

        let openItem = NSMenuItem(title: loc("打开 XiJian"), action: #selector(openMainWindow), keyEquivalent: "o")
        openItem.target = self
        menu.addItem(openItem)

        let inboxItem = NSMenuItem(title: loc("收件箱"), action: #selector(openInbox), keyEquivalent: "i")
        inboxItem.target = self
        menu.addItem(inboxItem)

        let safetyItem = NSMenuItem(title: loc("应急冻结"), action: #selector(triggerSafetyStop), keyEquivalent: "")
        safetyItem.target = self
        menu.addItem(safetyItem)

        menu.addItem(NSMenuItem.separator())

        let restartCoreItem = NSMenuItem(title: loc("重启 Core"), action: #selector(restartCore), keyEquivalent: "r")
        restartCoreItem.target = self
        menu.addItem(restartCoreItem)

        let showLogsItem = NSMenuItem(title: loc("查看日志"), action: #selector(showLogs), keyEquivalent: "l")
        showLogsItem.target = self
        menu.addItem(showLogsItem)

        menu.addItem(NSMenuItem.separator())

        let quitItem = NSMenuItem(title: loc("退出 XiJian"), action: #selector(quitApp), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        statusItem?.menu = menu
    }

    // MARK: - A7 主动发起（收件箱）

    private func registerInitiatedNotificationCategory() {
        let accept = UNNotificationAction(
            identifier: SystemInitiatedNotifier.acceptAction,
            title: loc("接受"),
            options: [.foreground]
        )
        let decline = UNNotificationAction(
            identifier: SystemInitiatedNotifier.declineAction,
            title: loc("拒绝"),
            options: []
        )
        let category = UNNotificationCategory(
            identifier: SystemInitiatedNotifier.categoryIdentifier,
            actions: [accept, decline],
            intentIdentifiers: [],
            options: []
        )
        let center = UNUserNotificationCenter.current()
        center.setNotificationCategories([category])
        center.delegate = self
    }

    /// Core 起来后把收件箱中枢挂上（Core 未运行时跳过）
    private func attachInitiatedCenter() {
        guard let info = coreManager.connectionInfo else { return }
        InitiatedActionCenter.shared.attach(baseURL: info.baseURL, token: info.token)
    }

    /// A8：桌宠与动态壁纸中枢（Core 未运行时跳过）
    private func attachDesktopCenter() {
        guard let info = coreManager.connectionInfo else { return }
        DesktopPetCenter.shared.attach(baseURL: info.baseURL, token: info.token)
        // A8 另一半：角色发起的桌面动作由这里轮询执行（服务端已按安全规则拦过）
        DesktopActionExecutor.shared.attach(baseURL: info.baseURL, token: info.token)
    }

    /// 前台也显示横幅（否则 App 在前台时通知静默）
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification,
                                withCompletionHandler completionHandler:
                                @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound, .list])
    }

    /// 点击通知本体 / 接受 / 拒绝
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let userInfo = response.notification.request.content.userInfo
        let actionID = userInfo["action_id"] as? String
        switch response.actionIdentifier {
        case SystemInitiatedNotifier.acceptAction:
            if let actionID {
                Task { await InitiatedActionCenter.shared.respondByID(actionID, response: .accepted) }
            }
        case SystemInitiatedNotifier.declineAction:
            if let actionID {
                Task { await InitiatedActionCenter.shared.respondByID(actionID, response: .declined) }
            }
        default:
            // 点通知本体：打开窗口并停在收件箱
            AppViewModel.shared.selectedTab = .inbox
            openMainWindow()
        }
        completionHandler()
    }

    @objc func openMainWindow() {
        NSApp.activate(ignoringOtherApps: true)
        for window in NSApp.windows {
            window.makeKeyAndOrderFront(self)
        }
    }

    @objc func triggerSafetyStop() {
        SafetyStopFlow.run()
    }

    @objc func openInbox() {
        AppViewModel.shared.selectedTab = .inbox
        openMainWindow()
    }

    @objc func restartCore() {
        Task {
            await coreManager.restartCore()
            attachInitiatedCenter()
            attachDesktopCenter()
        }
    }

    @objc func showLogs() {
        Self.showLogsAction()
    }

    /// 打开 Core 日志目录（静态版，供主菜单快捷键复用）
    @MainActor
    static func showLogsAction() {
        let logDir = CoreManager.shared.coreDirectory?.appendingPathComponent("logs")
        if let logDir = logDir, FileManager.default.fileExists(atPath: logDir.path) {
            NSWorkspace.shared.open(logDir)
        }
    }

    @objc func quitApp() {
        NSApp.terminate(nil)
    }
}
