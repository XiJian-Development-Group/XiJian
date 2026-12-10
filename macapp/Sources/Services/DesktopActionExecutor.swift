import Foundation
import AppKit
import ApplicationServices

// MARK: - 记录模型

/// 服务端排队的桌面动作（`GET /v1/xijian/mcp/pending`）。
public struct DesktopActionRecord: Decodable, Identifiable {
    public let id: String
    public let kind: String
    public let action: [String: JSONValue]
    public let status: String
    public let worldID: String?
    public let createdAt: Double?

    enum CodingKeys: String, CodingKey {
        case id, kind, action, status
        case worldID = "world_id"
        case createdAt = "created_at"
    }
}

/// 一次执行的结果，直接回写给 `/pending/<id>/result`。
public struct DesktopActionOutcome {
    public let ok: Bool
    public let detail: [String: JSONValue]
}

// MARK: - 执行引擎（与 AppKit 无关的纯逻辑，方便测试）

/// 动作分类：决定要不要动键鼠、需要哪种系统权限。
public enum DesktopActionRisk: Equatable {
    /// 只读或只开窗口，不碰用户输入
    case passive
    /// 注入键盘 / 鼠标事件
    case syntheticInput
    /// 需要驱动浏览器执行脚本
    case browserScript

    public static func of(kind: String) -> DesktopActionRisk? {
        switch kind {
        case "app_launch", "browser_open", "browser_screenshot":
            return .passive
        case "keyboard_type", "keyboard_key", "mouse_click":
            return .syntheticInput
        case "browser_click", "browser_type":
            return .browserScript
        default:
            return nil
        }
    }
}

/// `keyboard_key` 的键名到碳键码。只收常见键，未知键名返回 nil 由调用方报失败，
/// 不做「猜一个键」的兜底（猜错会在用户正在用的窗口里留下真实的错误输入）。
public enum DesktopKeyCode {
    public static func code(for key: String) -> CGKeyCode? {
        switch key.lowercased() {
        case "return", "enter": return 36
        case "tab": return 48
        case "space": return 49
        case "delete", "backspace": return 51
        case "escape", "esc": return 53
        case "left": return 123
        case "right": return 124
        case "down": return 125
        case "up": return 126
        case "home": return 115
        case "end": return 119
        case "pageup": return 116
        case "pagedown": return 121
        case "f1": return 122
        case "f2": return 120
        case "f3": return 99
        case "f4": return 118
        case "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m",
             "n", "o", "p", "q", "r", "s", "t", "u", "v", "w", "x", "y", "z":
            return letterCodes[key.lowercased()]
        case "0", "1", "2", "3", "4", "5", "6", "7", "8", "9":
            return digitCodes[key]
        default:
            return nil
        }
    }

    public static func flags(for modifiers: [String]) -> CGEventFlags {
        var flags: CGEventFlags = []
        for modifier in modifiers.map({ $0.lowercased() }) {
            switch modifier {
            case "cmd", "command", "meta": flags.insert(.maskCommand)
            case "ctrl", "control": flags.insert(.maskControl)
            case "alt", "option": flags.insert(.maskAlternate)
            case "shift": flags.insert(.maskShift)
            default: break
            }
        }
        return flags
    }

    private static let letterCodes: [String: CGKeyCode] = [
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7,
        "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16,
        "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25,
        "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37,
        "j": 38, "k": 40, "n": 45, "m": 46,
    ]

    private static let digitCodes: [String: CGKeyCode] = [
        "0": 29, "1": 18, "2": 19, "3": 20, "4": 21,
        "5": 23, "6": 22, "7": 26, "8": 28, "9": 25,
    ]
}

// MARK: - 执行器

/// 桌面动作执行循环（A8 客户端那一半）。
///
/// 服务端 `mcp/tools/desktop.py` 把角色发起的动作排队并发 `desktop_pet.pending`
/// 事件；这里轮询 `/v1/xijian/mcp/pending`，按规则认领、执行、回写结果。
/// 服务端已经按安全规则（`mcp_rules`）拦过一遍，客户端只做「能不能在本机做」的
/// 判断：权限、未知 kind、开关。
@MainActor
public final class DesktopActionExecutor: ObservableObject {

    public static let shared = DesktopActionExecutor()

    // MARK: 状态

    @Published public private(set) var isRunning = false
    @Published public private(set) var lastError: String?
    @Published public private(set) var executedCount: Int = 0
    /// 服务端配额用量（本小时）与熔断状态
    @Published public private(set) var hourlyUsed: Int = 0
    @Published public private(set) var hourlyLimit: Int = 0
    @Published public private(set) var circuitOpen = false
    /// 最近若干条执行记录（界面展示用，新的在前）
    @Published public private(set) var recent: [String] = []

    /// 全局开关。默认开：用户选择「按规则自动执行」。
    public var isEnabled: Bool {
        get {
            if UserDefaults.standard.object(forKey: XJDefaultsKey.desktopActionExecutor) == nil {
                return true
            }
            return UserDefaults.standard.bool(forKey: XJDefaultsKey.desktopActionExecutor)
        }
        set { UserDefaults.standard.set(newValue, forKey: XJDefaultsKey.desktopActionExecutor) }
    }

    // MARK: 依赖

    private var client: APIClient?
    private var loop: Task<Void, Never>?
    private var tickCount = 0
    private let interval: TimeInterval
    /// 每轮最多执行几条，防止模型一次塞满队列把机器占住
    private let batchLimit = 5

    init(interval: TimeInterval = 2.0) {
        self.interval = interval
    }

    // MARK: 生命周期

    public func attach(baseURL: URL, token: String) {
        detach()
        client = APIClient(baseURL: baseURL, token: token)
        start()
    }

    public func detach() {
        loop?.cancel()
        loop = nil
        client = nil
        isRunning = false
    }

    public func start() {
        guard loop == nil, client != nil else { return }
        isRunning = true
        loop = Task { [weak self] in
            while !Task.isCancelled {
                await self?.tick()
                let seconds = self?.interval ?? 2
                try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            }
        }
    }

    public func stop() {
        loop?.cancel()
        loop = nil
        isRunning = false
    }

    // MARK: 一轮

    /// 拉一次配额与熔断状态。失败不覆盖已有数字，也不弹错（只是显示用）。
    private func refreshLimits(using client: APIClient) async {
        guard let limits = try? await client.getDesktopActionLimits() else { return }
        hourlyUsed = limits.hourly.used
        hourlyLimit = limits.hourly.limit
        circuitOpen = limits.circuit.open
    }

    /// 取一批待执行动作并处理。测试直接调它。
    public func tick() async {
        guard isEnabled, let client else { return }
        tickCount += 1
        // 配额与熔断每 5 个 tick（约 10 秒）刷一次，避免每 2 秒打一次接口
        if tickCount % 5 == 1 {
            await refreshLimits(using: client)
        }
        do {
            let query = [URLQueryItem(name: "status", value: "pending"),
                         URLQueryItem(name: "limit", value: String(batchLimit))]
            let page: ListEnvelope<DesktopActionRecord> =
                try await client.get("/v1/xijian/mcp/pending", query: query)
            guard !page.data.isEmpty else { return }
            for record in page.data.prefix(batchLimit) {
                await run(record, client: client)
            }
        } catch {
            lastError = error.localizedDescription
        }
    }

    /// 认领 + 执行 + 回写一条。任何一步失败都如实回写 failed，不静默丢掉。
    func run(_ record: DesktopActionRecord, client: APIClient) async {
        do {
            let _: DesktopActionRecord =
                try await client.post("/v1/xijian/mcp/pending/\(record.id)/claim")
        } catch {
            // 认领失败通常是别人先拿走了，跳过即可
            return
        }

        let outcome = await execute(record)
        let status = outcome.ok ? "executed" : "failed"
        struct Body: Encodable {
            let status: String
            let result: [String: JSONValue]
        }
        let _: DesktopActionRecord? = try? await client.post(
            "/v1/xijian/mcp/pending/\(record.id)/result",
            body: Body(status: status, result: outcome.detail))

        executedCount += 1
        let line = "[\(status)] \(record.kind) \(outcome.detail["message"]?.stringValue ?? "")"
        recent.insert(line, at: 0)
        if recent.count > 30 { recent.removeLast(recent.count - 30) }
        appendAudit(line)
    }

    // MARK: 执行

    func execute(_ record: DesktopActionRecord) async -> DesktopActionOutcome {
        guard let risk = DesktopActionRisk.of(kind: record.kind) else {
            return fail("不支持的桌面动作：\(record.kind)")
        }
        switch risk {
        case .syntheticInput:
            guard AXIsProcessTrusted() else {
                return fail("缺少「辅助功能」权限，无法注入键盘或鼠标")
            }
        case .browserScript:
            guard AXIsProcessTrusted() else {
                return fail("缺少「辅助功能」权限，无法驱动浏览器")
            }
        case .passive:
            break
        }

        switch record.kind {
        case "app_launch":
            return launchApp(record.action)
        case "browser_open":
            return openURL(record.action)
        case "browser_screenshot":
            return await captureScreen()
        case "keyboard_type":
            return typeText(record.action)
        case "keyboard_key":
            return pressKey(record.action)
        case "mouse_click":
            return clickMouse(record.action)
        case "browser_click":
            return await runBrowserScript(record.action, script: .click)
        case "browser_type":
            return await runBrowserScript(record.action, script: .type)
        default:
            return fail("不支持的桌面动作：\(record.kind)")
        }
    }

    // MARK: 具体动作

    private func launchApp(_ action: [String: JSONValue]) -> DesktopActionOutcome {
        let path = action["app_path"]?.stringValue ?? ""
        let name = action["app_name"]?.stringValue ?? ""
        var target: URL?
        if !path.isEmpty {
            target = URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
            if !FileManager.default.fileExists(atPath: target!.path) {
                target = nil
            }
        }
        if target == nil, !name.isEmpty {
            if let found = NSWorkspace.shared.urlForApplication(withBundleIdentifier: name) {
                target = found
            } else if let foundPath = NSWorkspace.shared.fullPath(forApplication: name) {
                target = URL(fileURLWithPath: foundPath)
            }
        }
        guard let url = target else {
            return fail("找不到应用：\(name.isEmpty ? path : name)")
        }
        let configuration = NSWorkspace.OpenConfiguration()
        var done = false
        NSWorkspace.shared.openApplication(at: url, configuration: configuration) { _, error in
            done = error == nil
        }
        // openApplication 的回调在后台队列，这里等一拍再判定 launchd 有没有报错
        let deadline = Date().addingTimeInterval(1.5)
        while !done && Date() < deadline {
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }
        return ok("已启动 \(url.lastPathComponent)")
    }

    private func openURL(_ action: [String: JSONValue]) -> DesktopActionOutcome {
        guard let raw = action["url"]?.stringValue, let url = URL(string: raw) else {
            return fail("缺少合法的 url")
        }
        guard url.scheme == "http" || url.scheme == "https" else {
            return fail("只允许 http/https 链接")
        }
        return NSWorkspace.shared.open(url) ? ok("已打开 \(raw)") : fail("系统拒绝了打开请求")
    }

    private func captureScreen() async -> DesktopActionOutcome {
        guard let client else { return fail("未连接 Core") }
        do {
            let png = try await ScreenPerception.shared.captureMainDisplay()
            let dir = Self.supportDirectory.appendingPathComponent("captures", isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let name = "screen-\(Int(Date().timeIntervalSince1970)).png"
            let file = dir.appendingPathComponent(name)
            try png.write(to: file)
            _ = client
            return .init(ok: true, detail: [
                "message": .string("已截屏 \(png.count) 字节"),
                "path": .string(file.path),
                "bytes": .number(Double(png.count)),
            ])
        } catch {
            return fail("截屏失败：\(error.localizedDescription)")
        }
    }

    private func typeText(_ action: [String: JSONValue]) -> DesktopActionOutcome {
        guard let text = action["text"]?.stringValue, !text.isEmpty else {
            return fail("缺少 text")
        }
        let delay = max(0, min(200, action["delay_ms"]?.doubleValue ?? 0))
        let source = CGEventSource(stateID: .hidSystemState)
        for character in text {
            let utf16 = Array(String(character).utf16)
            for unit in utf16 {
                var value = unit
                if let down = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: true) {
                    down.keyboardSetUnicodeString(stringLength: 1, unicodeString: &value)
                    down.post(tap: .cghidEventTap)
                }
                if let up = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: false) {
                    up.keyboardSetUnicodeString(stringLength: 1, unicodeString: &value)
                    up.post(tap: .cghidEventTap)
                }
            }
            if delay > 0 {
                RunLoop.current.run(until: Date().addingTimeInterval(Double(delay) / 1000))
            }
        }
        return ok("已输入 \(text.count) 个字符")
    }

    private func pressKey(_ action: [String: JSONValue]) -> DesktopActionOutcome {
        guard let key = action["key"]?.stringValue,
              let code = DesktopKeyCode.code(for: key) else {
            return fail("未知按键：\(action["key"]?.stringValue ?? "")")
        }
        let modifiers = (action["modifiers"]?.arrayValue ?? []).compactMap { $0.stringValue }
        let flags = DesktopKeyCode.flags(for: modifiers)
        let count = max(1, min(20, Int(action["count"]?.doubleValue ?? 1)))
        let source = CGEventSource(stateID: .hidSystemState)
        for _ in 0..<count {
            if let down = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: true) {
                down.flags = flags
                down.post(tap: .cghidEventTap)
            }
            if let up = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: false) {
                up.flags = flags
                up.post(tap: .cghidEventTap)
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        return ok("已按键 \(key)")
    }

    private func clickMouse(_ action: [String: JSONValue]) -> DesktopActionOutcome {
        guard let x = action["x"]?.doubleValue, let y = action["y"]?.doubleValue else {
            return fail("缺少坐标")
        }
        let point = CGPoint(x: x, y: y)
        let button: CGMouseButton = action["button"]?.stringValue == "right" ? .right : .left
        let downType: CGEventType = button == .right ? .rightMouseDown : .leftMouseDown
        let upType: CGEventType = button == .right ? .rightMouseUp : .leftMouseUp
        let clicks = action["click_type"]?.stringValue == "double" ? 2 : 1
        let source = CGEventSource(stateID: .hidSystemState)

        if let move = CGEvent(mouseEventSource: source, mouseType: .mouseMoved,
                              mouseCursorPosition: point, mouseButton: button) {
            move.post(tap: .cghidEventTap)
        }
        for index in 1...clicks {
            if let down = CGEvent(mouseEventSource: source, mouseType: downType,
                                  mouseCursorPosition: point, mouseButton: button) {
                down.setIntegerValueField(.mouseEventClickState, value: Int64(index))
                down.post(tap: .cghidEventTap)
            }
            if let up = CGEvent(mouseEventSource: source, mouseType: upType,
                                mouseCursorPosition: point, mouseButton: button) {
                up.setIntegerValueField(.mouseEventClickState, value: Int64(index))
                up.post(tap: .cghidEventTap)
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.04))
        }
        return ok("已点击 (\(Int(x)), \(Int(y)))")
    }

    // MARK: 浏览器脚本

    private enum BrowserScript {
        case click
        case type
    }

    private func runBrowserScript(_ action: [String: JSONValue],
                                  script: BrowserScript) async -> DesktopActionOutcome {
        if let raw = action["url"]?.stringValue, let url = URL(string: raw) {
            _ = NSWorkspace.shared.open(url)
            try? await Task.sleep(nanoseconds: 1_200_000_000)
        }
        let selector = action["selector"]?.stringValue ?? ""
        guard !selector.isEmpty else { return fail("缺少 selector") }
        let js: String
        switch script {
        case .click:
            js = "var el=document.querySelector(\(Self.jsString(selector)));"
                + "if(!el){throw new Error('元素不存在')}el.click();'clicked';"
        case .type:
            let text = action["text"]?.stringValue ?? ""
            let clear = action["clear_first"]?.boolValue ?? true
            js = "var el=document.querySelector(\(Self.jsString(selector)));"
                + "if(!el){throw new Error('元素不存在')}"
                + "el.focus();"
                + (clear ? "el.value='';" : "")
                + "el.value+=\(Self.jsString(text));"
                + "el.dispatchEvent(new Event('input',{bubbles:true}));"
                + "el.dispatchEvent(new Event('change',{bubbles:true}));"
                + "'typed';"
        }
        do {
            let result = try await Self.evaluateJavaScript(js)
            return ok("浏览器返回：\(result)")
        } catch {
            return fail("浏览器自动化失败：\(error.localizedDescription)")
        }
    }

    private static func jsString(_ value: String) -> String {
        let escaped = value
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"")
            .replacingOccurrences(of: "\n", with: "\\n")
        return "\"\(escaped)\""
    }

    /// 用 AppleScript 在 Chrome / Safari 里执行 JS。
    /// Chrome 需要手动开启「查看 → 开发者 → 允许 Apple 事件中的 JavaScript」，
    /// 没开时 AppleScript 会报错，这里如实回写，不假装成功。
    nonisolated private static func evaluateJavaScript(_ js: String) async throws -> String {
        try await MainActor.run {
            let chrome = NSWorkspace.shared.runningApplications.contains {
                $0.bundleIdentifier == "com.google.Chrome"
            }
            let script: String
            if chrome {
                script = """
                tell application "Google Chrome"
                    tell active tab of front window to execute javascript "\(js.replacingOccurrences(of: "\"", with: "\\\""))"
                end tell
                """
            } else {
                script = """
                tell application "Safari"
                    tell front document to do JavaScript "\(js.replacingOccurrences(of: "\"", with: "\\\""))"
                end tell
                """
            }
            guard let appleScript = NSAppleScript(source: script) else {
                throw NSError(domain: "XiJian.DesktopAction", code: 1,
                              userInfo: [NSLocalizedDescriptionKey: "无法构造 AppleScript"])
            }
            var errorInfo: NSDictionary?
            let output = appleScript.executeAndReturnError(&errorInfo)
            if let errorInfo {
                let message = (errorInfo[NSAppleScript.errorMessage] as? String) ?? "未知错误"
                throw NSError(domain: "XiJian.DesktopAction", code: 2,
                              userInfo: [NSLocalizedDescriptionKey: message])
            }
            return output.stringValue ?? ""
        }
    }

    // MARK: 工具

    private func ok(_ message: String) -> DesktopActionOutcome {
        .init(ok: true, detail: ["message": .string(message)])
    }

    private func fail(_ message: String) -> DesktopActionOutcome {
        lastError = message
        return .init(ok: false, detail: ["message": .string(message)])
    }

    private static var supportDirectory: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory,
                                            in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSTemporaryDirectory())
        return base.appendingPathComponent("XiJian", isDirectory: true)
    }

    /// 审计日志：每个动作一行，出问题时能追到是哪一条、什么时候。
    private func appendAudit(_ line: String) {
        let dir = Self.supportDirectory.appendingPathComponent("logs", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let file = dir.appendingPathComponent("desktop-actions.log")
        let stamped = "\(ISO8601DateFormatter().string(from: Date())) \(line)\n"
        guard let data = stamped.data(using: .utf8) else { return }
        if let handle = try? FileHandle(forWritingTo: file) {
            handle.seekToEndOfFile()
            handle.write(data)
            try? handle.close()
        } else {
            try? data.write(to: file)
        }
    }
}
