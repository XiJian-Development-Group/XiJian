import AppKit
import SwiftUI
import XiJianKit

/// Touch Bar 控制器（规格 §B）。
///
/// 提供：侧边栏标签切换、Core 状态与重启、查看日志、聊天页新会话与停止生成。
/// Touch Bar 只在带 Touch Bar 的机型上出现，其它机型不受影响。
@MainActor
public final class TouchBarController: NSObject, NSTouchBarDelegate {

    public static let shared = TouchBarController()

    private let touchBar = NSTouchBar()
    private weak var attachedWindow: NSWindow?
    private var statusButton: NSButton?
    private var chatNewButton: NSButton?
    private var chatStopButton: NSButton?

    private override init() {
        super.init()
        touchBar.delegate = self
        touchBar.defaultItemIdentifiers = [
            .fixedSpaceLarge,
            .tabs,
            .fixedSpaceLarge,
            .coreStatus,
            .fixedSpaceSmall,
            .logs,
            .fixedSpaceLarge,
            .chatNew,
            .chatStop,
            .fixedSpaceLarge,
        ]
    }

    // MARK: 挂载

    /// 把 Touch Bar 装到某个窗口（同一窗口不重复设置）
    public func attach(to window: NSWindow?) {
        guard let window else { return }
        if attachedWindow !== window {
            window.touchBar = touchBar
            attachedWindow = window
        }
        refresh()
    }

    /// 刷新按钮状态（Core 运行状态、当前页签）
    public func refresh() {
        let core = CoreManager.shared
        let stateText: String
        switch core.state {
        case .running(let port):
            stateText = loc("Core 运行中 · %lld", Int64(port))
        case .starting:
            stateText = loc("Core 启动中")
        case .extracting:
            stateText = loc("Core 准备中")
        case .customServer:
            stateText = loc("使用自定义服务器")
        case .error(let message):
            stateText = message
        case .stopped:
            stateText = loc("Core 未运行")
        }
        statusButton?.title = stateText
        statusButton?.toolTip = loc("点一下重启 Core")

        let onChat = AppViewModel.shared.selectedTab == .chat
        chatNewButton?.isEnabled = onChat
        chatStopButton?.isEnabled = onChat
    }

    // MARK: NSTouchBarDelegate

    public func touchBar(_ touchBar: NSTouchBar,
                         makeItemForIdentifier identifier: NSTouchBarItem.Identifier) -> NSTouchBarItem? {
        switch identifier {
        case .tabs:
            let control = NSSegmentedControl(
                labels: AppViewModel.Tab.allCases.map(\.displayName),
                trackingMode: .selectOne,
                target: self,
                action: #selector(tabChanged(_:))
            )
            control.segmentStyle = .texturedRounded
            let item = NSCustomTouchBarItem(identifier: identifier)
            item.view = control
            return item

        case .coreStatus:
            let button = NSButton(title: loc("Core 未运行"), target: self,
                                  action: #selector(restartCore))
            button.bezelStyle = .rounded
            statusButton = button
            let item = NSCustomTouchBarItem(identifier: identifier)
            item.view = button
            return item

        case .logs:
            let button = NSButton(title: loc("查看日志"), target: self,
                                  action: #selector(showLogs))
            button.bezelStyle = .rounded
            let item = NSCustomTouchBarItem(identifier: identifier)
            item.view = button
            return item

        case .chatNew:
            let button = NSButton(title: loc("新会话"), target: self,
                                  action: #selector(newChatSession))
            button.bezelStyle = .rounded
            chatNewButton = button
            let item = NSCustomTouchBarItem(identifier: identifier)
            item.view = button
            return item

        case .chatStop:
            let button = NSButton(title: loc("停止生成"), target: self,
                                  action: #selector(stopStreaming))
            button.bezelStyle = .rounded
            chatStopButton = button
            let item = NSCustomTouchBarItem(identifier: identifier)
            item.view = button
            return item

        default:
            return nil
        }
    }

    // MARK: 动作

    @objc private func tabChanged(_ sender: NSSegmentedControl) {
        let index = sender.selectedSegment
        let tabs = AppViewModel.Tab.allCases
        guard index >= 0, index < tabs.count else { return }
        AppViewModel.shared.selectedTab = tabs[index]
        refresh()
    }

    @objc private func restartCore() {
        Task {
            await CoreManager.shared.restartCore()
            refresh()
        }
    }

    @objc private func showLogs() {
        AppDelegateBridge.showLogs()
    }

    @objc private func newChatSession() {
        Task { await ChatViewModel.shared.newSession() }
    }

    @objc private func stopStreaming() {
        ChatViewModel.shared.stopStreaming()
    }
}

// MARK: - 标识符

extension NSTouchBarItem.Identifier {
    static let tabs = NSTouchBarItem.Identifier("com.skyc8266.xijian.touchbar.tabs")
    static let coreStatus = NSTouchBarItem.Identifier("com.skyc8266.xijian.touchbar.coreStatus")
    static let logs = NSTouchBarItem.Identifier("com.skyc8266.xijian.touchbar.logs")
    static let chatNew = NSTouchBarItem.Identifier("com.skyc8266.xijian.touchbar.chatNew")
    static let chatStop = NSTouchBarItem.Identifier("com.skyc8266.xijian.touchbar.chatStop")
}

// MARK: - App 层桥接

/// AppDelegate 在 App target 里，TouchBar 在 Kit 里，用这个桥接日志入口。
public enum AppDelegateBridge {
    public static var logHandler: (() -> Void)?
    public static func showLogs() {
        logHandler?()
    }
}
