import XCTest
@testable import XiJianKit

/// A8 桌面动作执行器：动作分类、键码映射、记录解码、拒绝未知动作。
final class DesktopActionExecutorTests: XCTestCase {

    // MARK: - 分类

    func testRiskMappingCoversEveryServerKind() {
        let passive = ["app_launch", "browser_open", "browser_screenshot"]
        let synthetic = ["keyboard_type", "keyboard_key", "mouse_click"]
        let scripted = ["browser_click", "browser_type"]

        for kind in passive {
            XCTAssertEqual(DesktopActionRisk.of(kind: kind), .passive, kind)
        }
        for kind in synthetic {
            XCTAssertEqual(DesktopActionRisk.of(kind: kind), .syntheticInput, kind)
        }
        for kind in scripted {
            XCTAssertEqual(DesktopActionRisk.of(kind: kind), .browserScript, kind)
        }
        XCTAssertNil(DesktopActionRisk.of(kind: "shell_exec"))
        XCTAssertNil(DesktopActionRisk.of(kind: ""))
    }

    // MARK: - 键码

    func testKeyCodesForCommonKeys() {
        XCTAssertEqual(DesktopKeyCode.code(for: "return"), 36)
        XCTAssertEqual(DesktopKeyCode.code(for: "Escape"), 53)
        XCTAssertEqual(DesktopKeyCode.code(for: "space"), 49)
        XCTAssertEqual(DesktopKeyCode.code(for: "A"), 0)
        XCTAssertEqual(DesktopKeyCode.code(for: "z"), 6)
        XCTAssertEqual(DesktopKeyCode.code(for: "9"), 25)
        // 未知键名必须返回 nil：猜一个键会在用户正用的窗口里留下错误输入
        XCTAssertNil(DesktopKeyCode.code(for: "mediaplaypause"))
        XCTAssertNil(DesktopKeyCode.code(for: "中"))
    }

    func testModifierFlags() {
        let flags = DesktopKeyCode.flags(for: ["cmd", "shift"])
        XCTAssertTrue(flags.contains(.maskCommand))
        XCTAssertTrue(flags.contains(.maskShift))
        XCTAssertFalse(flags.contains(.maskControl))

        let control = DesktopKeyCode.flags(for: ["Control", "alt"])
        XCTAssertTrue(control.contains(.maskControl))
        XCTAssertTrue(control.contains(.maskAlternate))
        XCTAssertTrue(DesktopKeyCode.flags(for: ["nonsense"]).isEmpty)
    }

    // MARK: - 解码

    func testDecodePendingRecord() throws {
        let json = """
        {
          "id": "act_1",
          "kind": "mouse_click",
          "action": {"x": 120, "y": 240, "button": "left", "click_type": "double"},
          "status": "pending",
          "world_id": "world_modern_tokyo",
          "created_at": 1765000000.5
        }
        """.data(using: .utf8)!

        let record = try JSONDecoder().decode(DesktopActionRecord.self, from: json)
        XCTAssertEqual(record.id, "act_1")
        XCTAssertEqual(record.kind, "mouse_click")
        XCTAssertEqual(record.status, "pending")
        XCTAssertEqual(record.worldID, "world_modern_tokyo")
        XCTAssertEqual(record.action["x"]?.doubleValue, 120)
        XCTAssertEqual(record.action["click_type"]?.stringValue, "double")
    }

    // MARK: - 拒绝未知动作

    @MainActor
    func testUnsupportedKindReportsFailureInsteadOfPretending() async {
        let executor = DesktopActionExecutor(interval: 60)
        let record = DesktopActionRecord(
            id: "act_x", kind: "shell_exec", action: [:], status: "pending",
            worldID: nil, createdAt: nil)
        let outcome = await executor.execute(record)
        XCTAssertFalse(outcome.ok)
        XCTAssertEqual(outcome.detail["message"]?.stringValue?.contains("不支持"), true)
    }

    @MainActor
    func testOpenNonHTTPURLIsRejected() async {
        let executor = DesktopActionExecutor(interval: 60)
        let record = DesktopActionRecord(
            id: "act_y", kind: "browser_open",
            action: ["url": .string("file:///etc/passwd")],
            status: "pending", worldID: nil, createdAt: nil)
        let outcome = await executor.execute(record)
        XCTAssertFalse(outcome.ok)
        // 不能因为「是 URL」就放行 file:// 之类的 scheme
    }
}
