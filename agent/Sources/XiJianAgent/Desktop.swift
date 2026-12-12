import AppKit
import Foundation

/// 桌宠与壁纸。两者都直接操作系统，所以放在 Agent 里；
/// Core 只通过 HTTP 说要什么，不碰 AppKit。

// MARK: - 壁纸

enum WallpaperService {
    static func currentPath() -> String? {
        guard let screen = NSScreen.main,
              let url = NSWorkspace.shared.desktopImageURL(for: screen) else { return nil }
        return url.path
    }

    /// 记住换之前的壁纸，`restore()` 用。
    private static var previousPath: String?

    static func set(path: String) throws {
        let url = URL(fileURLWithPath: path)
        guard FileManager.default.fileExists(atPath: url.path) else {
            throw DesktopError.missingImage(path)
        }
        guard NSImage(contentsOf: url) != nil else {
            throw DesktopError.notAnImage(path)
        }
        if previousPath == nil { previousPath = currentPath() }
        for screen in NSScreen.screens {
            try NSWorkspace.shared.setDesktopImageURL(url, for: screen, options: [:])
        }
    }

    /// 恢复到设置前的壁纸；没有记录时什么都不做。
    static func restore() -> String? {
        guard let previous = previousPath else { return nil }
        let url = URL(fileURLWithPath: previous)
        if FileManager.default.fileExists(atPath: url.path) {
            for screen in NSScreen.screens {
                try? NSWorkspace.shared.setDesktopImageURL(url, for: screen, options: [:])
            }
        }
        previousPath = nil
        return previous
    }
}

// MARK: - 桌宠

struct PetSpec {
    var name: String
    var text: String
    var avatarPath: String?
    var openURL: String?
    var x: Double?
    var y: Double?

    /// 解析 Core 传来的请求体；name 必填。
    static func parse(_ body: [String: Any]?) -> PetSpec? {
        guard let body, let name = body["name"] as? String, !name.isEmpty else { return nil }
        return PetSpec(
            name: name,
            text: body["text"] as? String ?? "",
            avatarPath: body["avatar_path"] as? String,
            openURL: body["url"] as? String,
            x: body["x"] as? Double,
            y: body["y"] as? Double
        )
    }
}

enum DesktopError: LocalizedError {
    case missingImage(String)
    case notAnImage(String)

    var errorDescription: String? {
        switch self {
        case .missingImage(let path): return "找不到图片：\(path)"
        case .notAnImage(let path): return "不是可用的图片：\(path)"
        }
    }
}

/// 桌宠面板：无边框、不抢焦点、置顶、可拖动，点一下打开 WebUI。
final class PetPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class DesktopController {
    static let shared = DesktopController()

    /// headless 模式不建窗口，接口返回原因而不是假装成功。
    var headless = false

    private var panel: PetPanel?
    private var current: PetSpec?

    func status() -> [String: Any] {
        var result: [String: Any] = ["shown": panel?.isVisible == true]
        if let current {
            result["name"] = current.name
        }
        if let panel {
            result["x"] = Double(panel.frame.origin.x)
            result["y"] = Double(panel.frame.origin.y)
        }
        if headless { result["headless"] = true }
        return result
    }

    func show(_ spec: PetSpec) -> [String: Any] {
        guard !headless else {
            return ["shown": false, "reason": "headless"]
        }
        return onMain {
            self.current = spec
            if let existing = self.panel {
                existing.orderOut(nil)
                existing.close()
                self.panel = nil
            }
            let panel = self.makePanel(spec)
            self.panel = panel
            panel.orderFrontRegardless()
            return ["shown": true, "name": spec.name, "x": Double(panel.frame.origin.x), "y": Double(panel.frame.origin.y)]
        }
    }

    func hide() -> [String: Any] {
        guard !headless else { return ["shown": false, "reason": "headless"] }
        return onMain {
            self.panel?.orderOut(nil)
            self.panel?.close()
            self.panel = nil
            self.current = nil
            return ["shown": false]
        }
    }

    // MARK: - 窗口

    private func makePanel(_ spec: PetSpec) -> PetPanel {
        let width: CGFloat = 236
        let height: CGFloat = 64
        let origin = panelOrigin(spec: spec, size: NSSize(width: width, height: height))

        let panel = PetPanel(
            contentRect: NSRect(origin: origin, size: NSSize(width: width, height: height)),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.level = .floating
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.isMovableByWindowBackground = true
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        panel.hidesOnDeactivate = false

        let effect = NSVisualEffectView(frame: NSRect(x: 0, y: 0, width: width, height: height))
        effect.material = .hudWindow
        effect.blendingMode = .behindWindow
        effect.state = .active
        effect.wantsLayer = true
        effect.layer?.cornerRadius = 16
        effect.layer?.masksToBounds = true

        let avatar = NSImageView(frame: NSRect(x: 14, y: 14, width: 36, height: 36))
        avatar.image = avatarImage(for: spec)
        avatar.imageScaling = .scaleProportionallyUpOrDown
        avatar.wantsLayer = true
        avatar.layer?.cornerRadius = 18
        avatar.layer?.masksToBounds = true

        let name = NSTextField(labelWithString: spec.name)
        name.font = .systemFont(ofSize: 12.5, weight: .semibold)
        name.textColor = .labelColor
        name.lineBreakMode = .byTruncatingTail

        let text = NSTextField(labelWithString: spec.text)
        text.font = .systemFont(ofSize: 11)
        text.textColor = .secondaryLabelColor
        text.lineBreakMode = .byTruncatingTail
        text.maximumNumberOfLines = 1

        let stack = NSStackView(views: [name, text])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 1
        stack.frame = NSRect(x: 60, y: 14, width: width - 74, height: 36)

        effect.addSubview(avatar)
        effect.addSubview(stack)

        if let url = spec.openURL, let target = URL(string: url) {
            let click = NSClickGestureRecognizer(target: ClickTarget.shared, action: #selector(ClickTarget.open(_:)))
            ClickTarget.shared.url = target
            effect.addGestureRecognizer(click)
        }

        panel.contentView = effect
        return panel
    }

    private func panelOrigin(spec: PetSpec, size: NSSize) -> NSPoint {
        if let x = spec.x, let y = spec.y {
            return NSPoint(x: x, y: y)
        }
        guard let screen = NSScreen.main else { return NSPoint(x: 80, y: 80) }
        let frame = screen.visibleFrame
        return NSPoint(
            x: frame.maxX - size.width - 24,
            y: frame.minY + 24
        )
    }

    private func avatarImage(for spec: PetSpec) -> NSImage {
        if let path = spec.avatarPath, let image = NSImage(contentsOfFile: path) {
            return image
        }
        return AvatarImage.make(initial: String(spec.name.prefix(1)), size: NSSize(width: 36, height: 36))
    }

    /// 主线程同步执行；HTTP 处理在后台队列，不会死锁。
    private func onMain<T>(_ body: @escaping () -> T) -> T {
        if Thread.isMainThread { return body() }
        return DispatchQueue.main.sync(execute: body)
    }
}

/// 点击桌宠时打开 WebUI。用单例是因为 gesture target 不能是临时对象。
final class ClickTarget: NSObject {
    static let shared = ClickTarget()
    var url: URL?

    @objc func open(_ sender: NSClickGestureRecognizer) {
        guard let url else { return }
        NSWorkspace.shared.open(url)
    }
}

/// 没有头像文件时画一个圆形首字图标。
enum AvatarImage {
    static func make(initial: String, size: NSSize) -> NSImage {
        let image = NSImage(size: size)
        image.lockFocus()
        let rect = NSRect(origin: .zero, size: size)
        NSColor.controlAccentColor.withAlphaComponent(0.22).setFill()
        NSBezierPath(ovalIn: rect).fill()
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: size.height * 0.44, weight: .semibold),
            .foregroundColor: NSColor.labelColor,
        ]
        let text = initial as NSString
        let textSize = text.size(withAttributes: attributes)
        text.draw(
            at: NSPoint(x: (size.width - textSize.width) / 2, y: (size.height - textSize.height) / 2),
            withAttributes: attributes
        )
        image.unlockFocus()
        return image
    }
}
