import AppKit
import CoreGraphics
import Foundation
import UserNotifications

/// Agent 的 HTTP 路由。只做原生能力，不承载业务。
struct AgentService {
    let token: String
    var version: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "dev"
    }

    func handle(_ request: HTTPRequest) -> HTTPResponse {
        if request.path == "/healthz", request.method == "GET" {
            return .json(["ok": true, "agent": "xijian-agent", "version": version])
        }

        guard authorized(request) else {
            return .json(["error": "invalid_token"], status: 401)
        }

        switch (request.method, request.path) {
        case ("GET", "/v1/agent/permissions"):
            return .json(Permissions.snapshot())

        case ("POST", "/v1/agent/permissions/request"):
            guard let kind = request.json()?["kind"] as? String else {
                return .json(["error": "kind is required"], status: 400)
            }
            return .json(Permissions.request(kind: kind))

        case ("POST", "/v1/agent/permissions/open"):
            guard let kind = request.json()?["kind"] as? String else {
                return .json(["error": "kind is required"], status: 400)
            }
            Permissions.openSettings(for: kind)
            return .json(["opened": kind])

        case ("POST", "/v1/agent/notify"):
            return notify(request)

        case ("GET", "/v1/agent/screen/windows"):
            return .json(["windows": windowList()])

        case ("POST", "/v1/agent/input/key"):
            return keyEvent(request)

        case ("POST", "/v1/agent/input/type"):
            return typeText(request)

        case ("POST", "/v1/agent/input/mouse"):
            return mouseEvent(request)

        case ("GET", "/v1/agent/wallpaper"):
            return .json(["path": WallpaperService.currentPath() ?? ""])

        case ("POST", "/v1/agent/wallpaper"):
            guard let path = request.json()?["path"] as? String, !path.isEmpty else {
                return .json(["error": "path is required"], status: 400)
            }
            do {
                try WallpaperService.set(path: path)
                return .json(["set": true, "path": path])
            } catch {
                return .json(["error": error.localizedDescription], status: 400)
            }

        case ("DELETE", "/v1/agent/wallpaper"):
            let restored = WallpaperService.restore()
            return .json(["restored": restored ?? ""])

        case ("GET", "/v1/agent/pet"):
            return .json(DesktopController.shared.status())

        case ("POST", "/v1/agent/pet"):
            guard let spec = PetSpec.parse(request.json()) else {
                return .json(["error": "name is required"], status: 400)
            }
            return .json(DesktopController.shared.show(spec))

        case ("DELETE", "/v1/agent/pet"):
            return .json(DesktopController.shared.hide())

        default:
            return .json(["error": "not_found"], status: 404)
        }
    }

    // MARK: - 鉴权

    private func authorized(_ request: HTTPRequest) -> Bool {
        guard let header = request.header("authorization"), header.hasPrefix("Bearer ") else {
            return false
        }
        let presented = String(header.dropFirst("Bearer ".count)).trimmingCharacters(in: .whitespaces)
        let a = Array(presented.utf8)
        let b = Array(token.utf8)
        guard a.count == b.count else { return false }
        var diff: UInt8 = 0
        for index in a.indices { diff |= a[index] ^ b[index] }
        return diff == 0
    }

    // MARK: - 通知

    private func notify(_ request: HTTPRequest) -> HTTPResponse {
        guard Bundle.main.bundleIdentifier != nil else {
            return .json(
                ["error": "notifications_require_app_bundle",
                 "note": "通知需要以 .app 运行，命令行裸二进制不发系统通知。"],
                status: 503
            )
        }
        guard let body = request.json(),
              let title = body["title"] as? String, !title.isEmpty else {
            return .json(["error": "title is required"], status: 400)
        }
        let text = body["body"] as? String ?? ""
        let subtitle = body["subtitle"] as? String

        FileHandle.standardError.write(Data("notify: \(title) | \(text)\n".utf8))
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = text
            if let subtitle { content.subtitle = subtitle }
            content.sound = .default
            let item = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
            center.add(item, withCompletionHandler: nil)
        }
        return .json(["queued": true])
    }

    // MARK: - 屏幕

    private func windowList() -> [[String: Any]] {
        let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let raw = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else {
            return []
        }
        return raw.compactMap { info in
            guard let owner = info[kCGWindowOwnerName as String] as? String,
                  let boundsDict = info[kCGWindowBounds as String] as? [String: Any] else {
                return nil
            }
            var item: [String: Any] = [
                "owner": owner,
                "window_id": info[kCGWindowNumber as String] ?? 0,
                "layer": info[kCGWindowLayer as String] ?? 0,
            ]
            if let name = info[kCGWindowName as String] as? String, !name.isEmpty {
                item["title"] = name
            }
            item["bounds"] = boundsDict
            return item
        }
    }

    // MARK: - 输入

    private func keyEvent(_ request: HTTPRequest) -> HTTPResponse {
        guard Permissions.accessibility else {
            return .json(["error": "accessibility_required"], status: 403)
        }
        guard let body = request.json(),
              let keyCodeRaw = body["key_code"] as? Int,
              let keyCode = CGKeyCode(exactly: keyCodeRaw) else {
            return .json(["error": "key_code (int) is required"], status: 400)
        }
        let down = body["down"] as? Bool ?? true
        let flags = CGEventFlags.from(body["modifiers"] as? [String] ?? [])
        let source = CGEventSource(stateID: .hidSystemState)
        guard let event = CGEvent(keyboardEventSource: source, virtualKey: keyCode, keyDown: down) else {
            return .json(["error": "event_creation_failed"], status: 500)
        }
        event.flags = flags
        event.post(tap: .cghidEventTap)
        return .json(["posted": true])
    }

    private func typeText(_ request: HTTPRequest) -> HTTPResponse {
        guard Permissions.accessibility else {
            return .json(["error": "accessibility_required"], status: 403)
        }
        guard let body = request.json(), let text = body["text"] as? String, !text.isEmpty else {
            return .json(["error": "text is required"], status: 400)
        }
        let source = CGEventSource(stateID: .hidSystemState)
        let utf16 = Array(text.utf16)
        guard let event = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: true) else {
            return .json(["error": "event_creation_failed"], status: 500)
        }
        event.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: utf16)
        event.post(tap: .cghidEventTap)
        let up = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: false)
        up?.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: utf16)
        up?.post(tap: .cghidEventTap)
        return .json(["typed": utf16.count])
    }

    private func mouseEvent(_ request: HTTPRequest) -> HTTPResponse {
        guard Permissions.accessibility else {
            return .json(["error": "accessibility_required"], status: 403)
        }
        guard let body = request.json(),
              let x = body["x"] as? Double, let y = body["y"] as? Double else {
            return .json(["error": "x and y are required"], status: 400)
        }
        let action = body["action"] as? String ?? "move"
        let point = CGPoint(x: x, y: y)
        let source = CGEventSource(stateID: .hidSystemState)

        let type: CGEventType
        switch action {
        case "move": type = .mouseMoved
        case "down": type = .leftMouseDown
        case "up": type = .leftMouseUp
        case "click": type = .leftMouseDown
        default: return .json(["error": "unknown action"], status: 400)
        }

        guard let event = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: point, mouseButton: .left) else {
            return .json(["error": "event_creation_failed"], status: 500)
        }
        event.post(tap: .cghidEventTap)
        if action == "click" {
            let up = CGEvent(mouseEventSource: source, mouseType: .leftMouseUp, mouseCursorPosition: point, mouseButton: .left)
            up?.post(tap: .cghidEventTap)
        }
        return .json(["posted": true, "action": action])
    }
}

extension CGEventFlags {
    static func from(_ names: [String]) -> CGEventFlags {
        var flags: CGEventFlags = []
        for name in names {
            switch name.lowercased() {
            case "cmd", "command": flags.insert(.maskCommand)
            case "shift": flags.insert(.maskShift)
            case "alt", "option": flags.insert(.maskAlternate)
            case "ctrl", "control": flags.insert(.maskControl)
            default: break
            }
        }
        return flags
    }
}
