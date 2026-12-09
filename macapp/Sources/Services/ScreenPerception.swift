import Foundation
import AppKit
import ScreenCaptureKit
import CoreGraphics

/// 屏幕感知：抓一张当前主屏画面，交给多模态模型描述（A8 US-A8-02 的感知一半）。
///
/// 需要「屏幕录制」权限；第一次抓图时系统会弹授权框，拒绝后返回明确错误。
@MainActor
final class ScreenPerception {

    static let shared = ScreenPerception()

    private init() {}

    /// 抓主屏并让多模态模型描述。返回模型给出的文本。
    func describe(question: String, client: APIClient, model: String? = nil) async throws -> String {
        let png = try await captureMainDisplay()
        let base64 = png.base64EncodedString()

        var body: [String: JSONValue] = [
            "messages": .array([
                .object([
                    "role": .string("user"),
                    "content": .array([
                        .object(["type": .string("text"), "text": .string(question)]),
                        .object([
                            "type": .string("image_url"),
                            "image_url": .object([
                                "url": .string("data:image/png;base64,\(base64)")
                            ]),
                        ]),
                    ]),
                ])
            ]),
            "max_tokens": .number(512),
        ]
        if let model, !model.isEmpty {
            body["model"] = .string(model)
        }

        struct Envelope: Decodable {
            struct Choice: Decodable {
                struct Message: Decodable { let content: String? }
                let message: Message?
            }
            let choices: [Choice]?
        }
        let envelope: Envelope = try await client.post("/v1/multimodal/completions",
                                                       body: body)
        let text = envelope.choices?.first?.message?.content ?? ""
        if text.isEmpty {
            throw ScreenPerceptionError.emptyResponse
        }
        return text
    }

    /// 抓主屏 PNG。优先 ScreenCaptureKit，失败时退回 CGDisplay。
    func captureMainDisplay() async throws -> Data {
        if #available(macOS 14.0, *) {
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(
                    false, onScreenWindowsOnly: false)
                guard let display = content.displays.first else {
                    throw ScreenPerceptionError.noDisplay
                }
                let filter = SCContentFilter(display: display, excludingWindows: [])
                let config = SCStreamConfiguration()
                config.width = display.width
                config.height = display.height
                config.showsCursor = false
                let image = try await SCScreenshotManager.captureImage(
                    contentFilter: filter, configuration: config)
                guard let data = NSBitmapImageRep(cgImage: image)
                    .representation(using: .png, properties: [:]) else {
                    throw ScreenPerceptionError.encodeFailed
                }
                return data
            } catch let error as ScreenPerceptionError {
                throw error
            } catch {
                throw ScreenPerceptionError.captureFailed(error.localizedDescription)
            }
        }
        // macOS 14 以下（当前部署目标是 14.0，这条仅作保护）
        guard let image = CGDisplayCreateImage(CGMainDisplayID()),
              let data = NSBitmapImageRep(cgImage: image)
                .representation(using: .png, properties: [:]) else {
            throw ScreenPerceptionError.captureFailed(loc("无法抓取屏幕，请检查「屏幕录制」权限"))
        }
        return data
    }
}

enum ScreenPerceptionError: LocalizedError {
    case noDisplay
    case encodeFailed
    case emptyResponse
    case captureFailed(String)

    var errorDescription: String? {
        switch self {
        case .noDisplay:
            return loc("没有找到可用的显示器")
        case .encodeFailed:
            return loc("屏幕截图编码失败")
        case .emptyResponse:
            return loc("模型没有返回内容")
        case .captureFailed(let message):
            return loc("抓取屏幕失败：%@（请检查「屏幕录制」权限）", message)
        }
    }
}
