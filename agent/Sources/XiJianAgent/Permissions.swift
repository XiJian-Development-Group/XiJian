import AppKit
import Foundation

/// 系统权限状态与请求入口。
enum Permissions {
    static var accessibility: Bool {
        AXIsProcessTrusted()
    }

    static var screenRecording: Bool {
        CGPreflightScreenCaptureAccess()
    }

    static var notifications: String {
        "unknown"
    }

    /// 把用户送到系统设置的对应面板。
    static func openSettings(for kind: String) {
        let url: String
        switch kind {
        case "accessibility":
            url = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
        case "screen":
            url = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
        case "notifications":
            url = "x-apple.systempreferences:com.apple.Notifications-Settings.extension"
        default:
            url = "x-apple.systempreferences:com.apple.preference.security"
        }
        if let target = URL(string: url) {
            NSWorkspace.shared.open(target)
        }
    }

    /// 触发系统授权提示（辅助功能会弹一次，屏幕录制会弹一次）。
    static func request(kind: String) -> [String: Any] {
        switch kind {
        case "accessibility":
            let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true]
            let trusted = AXIsProcessTrustedWithOptions(options as CFDictionary)
            return ["kind": kind, "granted": trusted]
        case "screen":
            let granted = CGRequestScreenCaptureAccess()
            return ["kind": kind, "granted": granted]
        default:
            return ["kind": kind, "granted": false, "note": "未知权限类型"]
        }
    }

    static func snapshot() -> [String: Any] {
        [
            "accessibility": accessibility,
            "screen_recording": screenRecording,
            "notifications": notifications,
            "bundle": Bundle.main.bundleIdentifier ?? "",
        ]
    }
}
