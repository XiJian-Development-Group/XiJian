import AppKit
import Carbon.HIToolbox
import XiJianKit

// MARK: - A5.2 应急快捷键

/// 全局快捷键 ⌃⌥⌘Q：冻结世界（safety_stop），随后让用户选择清理并恢复或保持冻结。
///
/// 规格 A5.2 把「安全终止响应」拆成两半：服务端负责策略与状态机，
/// 客户端负责快捷键与确认界面。这里补客户端这一半。
@MainActor
public final class SafetyStopHotkey {

    public static let shared = SafetyStopHotkey()

    private var hotKeyRef: EventHotKeyRef?
    private var eventHandler: EventHandlerRef?
    private var onTrigger: (() -> Void)?

    private init() {}

    /// 注册快捷键；重复调用会先卸载旧的。
    @discardableResult
    public func install(onTrigger: @escaping () -> Void) -> Bool {
        uninstall()
        self.onTrigger = onTrigger

        var hotKeyID = EventHotKeyID(signature: OSType(0x584A5353), id: 1)  // 'XJSS'
        let modifiers = UInt32(controlKey | optionKey | cmdKey)
        let status = RegisterEventHotKey(
            UInt32(kVK_ANSI_Q), modifiers, hotKeyID,
            GetApplicationEventTarget(), 0, &hotKeyRef
        )
        guard status == noErr else {
            hotKeyRef = nil
            return false
        }

        var eventType = EventTypeSpec(eventClass: OSType(kEventClassKeyboard),
                                      eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, userData in
            guard let userData else { return noErr }
            let hotkey = Unmanaged<SafetyStopHotkey>.fromOpaque(userData).takeUnretainedValue()
            MainActor.assumeIsolated { hotkey.onTrigger?() }
            return noErr
        }, 1, &eventType, Unmanaged.passUnretained(self).toOpaque(), &eventHandler)

        _ = hotKeyID
        return true
    }

    public func uninstall() {
        if let hotKeyRef {
            UnregisterEventHotKey(hotKeyRef)
        }
        hotKeyRef = nil
        if let eventHandler {
            RemoveEventHandler(eventHandler)
        }
        eventHandler = nil
    }
}

// MARK: - API

extension APIClient {

    /// 发起安全终止（冻结）。
    @discardableResult
    func postSafetyStop(reason: String?, worldID: String?) async throws -> [String: JSONValue] {
        struct Body: Encodable {
            let reason: String?
            let world_id: String?
            let source: String?
        }
        return try await post("/v1/xijian/mcp/safety_stop",
                              body: Body(reason: reason, world_id: worldID,
                                         source: "macapp.hotkey"))
    }

    @discardableResult
    func confirmSafetyStop(freezeID: String) async throws -> [String: JSONValue] {
        try await post("/v1/xijian/mcp/safety_stop/\(freezeID)/confirm")
    }

    @discardableResult
    func cancelSafetyStop(freezeID: String) async throws -> [String: JSONValue] {
        try await post("/v1/xijian/mcp/safety_stop/\(freezeID)/cancel")
    }
}

// MARK: - 交互流程

/// 快捷键触发后的完整流程：冻结 → 提示用户 → 回写选择。
@MainActor
public enum SafetyStopFlow {

    public static func run() {
        guard let info = CoreManager.shared.connectionInfo else {
            presentError(loc("Core 未运行，无法执行安全终止"))
            return
        }
        let client = APIClient(baseURL: info.baseURL, token: info.token)
        Task {
            do {
                let record = try await client.postSafetyStop(reason: loc("用户按下应急快捷键"),
                                                            worldID: nil)
                let freezeID = record["id"]?.stringValue
                    ?? record["freeze_id"]?.stringValue
                    ?? ""
                presentChoice(freezeID: freezeID, client: client)
            } catch {
                presentError(loc("安全终止失败：%@", error.localizedDescription))
            }
        }
    }

    private static func presentChoice(freezeID: String, client: APIClient) {
        let alert = NSAlert()
        alert.messageText = loc("已冻结")
        alert.informativeText = loc("角色的电脑操作已暂停。要清理状态并恢复，还是保持冻结？")
        alert.alertStyle = .warning
        alert.addButton(withTitle: loc("清理并恢复"))
        alert.addButton(withTitle: loc("保持冻结"))
        NSApp.activate(ignoringOtherApps: true)
        let response = alert.runModal()
        guard !freezeID.isEmpty else { return }
        Task {
            do {
                if response == .alertFirstButtonReturn {
                    _ = try await client.confirmSafetyStop(freezeID: freezeID)
                } else {
                    _ = try await client.cancelSafetyStop(freezeID: freezeID)
                }
            } catch {
                presentError(loc("回写安全终止结果失败：%@", error.localizedDescription))
            }
        }
    }

    private static func presentError(_ message: String) {
        let alert = NSAlert()
        alert.messageText = loc("应急快捷键")
        alert.informativeText = message
        alert.alertStyle = .informational
        alert.addButton(withTitle: loc("好"))
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }
}
