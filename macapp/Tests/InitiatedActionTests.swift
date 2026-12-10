import XCTest
@testable import XiJianKit

/// A7 主动发起：模型解码 + 收件箱中枢行为。
@MainActor
final class InitiatedActionTests: XCTestCase {

    private let decoder = JSONDecoder()

    // MARK: - 模型

    func testDecodesServerRecord() throws {
        let json = """
        {"id":"cia_1","character_id":"char_1","kind":"voice_call",
         "payload":{"text":"想听听你的声音"},"status":"pending",
         "triggered_at":1718000000,"user_response":null,"responded_at":null,
         "created_at":1718000000,"updated_at":1718000000}
        """
        let action = try decoder.decode(InitiatedAction.self, from: Data(json.utf8))
        XCTAssertEqual(action.id, "cia_1")
        XCTAssertEqual(action.characterID, "char_1")
        XCTAssertEqual(action.kindValue, .voiceCall)
        XCTAssertEqual(action.statusValue, .pending)
        XCTAssertTrue(action.isPending)
        XCTAssertEqual(action.previewText, "想听听你的声音")
    }

    func testDecodesWebSocketPayloadUsingActionID() throws {
        let event = WebSocketEvent(
            id: nil,
            type: "character.initiated_action",
            ts: 1718000000,
            data: .object([
                "action_id": .string("cia_2"),
                "character_id": .string("char_2"),
                "kind": .string("message"),
                "status": .string("sent"),
                "payload": .object(["text": .string("在吗")]),
            ])
        )
        let action = try XCTUnwrap(InitiatedAction(eventData: event.data))
        XCTAssertEqual(action.id, "cia_2")
        XCTAssertEqual(action.characterID, "char_2")
        XCTAssertTrue(action.isPending, "sent 也算等待回应")
    }

    func testPreviewFallsBackByKind() {
        let message = InitiatedAction(id: "a", characterID: "c", kind: .message,
                                      payload: [:], status: .pending)
        XCTAssertFalse(message.previewText.isEmpty)
        let call = InitiatedAction(id: "b", characterID: "c", kind: .voiceCall,
                                   payload: [:], status: .pending)
        XCTAssertNotEqual(message.previewText, call.previewText)
    }

    func testNotificationSettingsDecode() throws {
        let json = """
        {"character_id":"__global__","enabled":false,"kind":"message",
         "cooldown_seconds":600,"max_per_hour":3,"emotion_threshold":0.4,
         "last_triggered_at":null}
        """
        let settings = try decoder.decode(InitiatedNotificationSettings.self, from: Data(json.utf8))
        XCTAssertFalse(settings.enabled)
        XCTAssertEqual(settings.kind, "message")
        XCTAssertEqual(settings.cooldownSeconds, 600)
        XCTAssertEqual(settings.maxPerHour, 3)
        XCTAssertEqual(settings.emotionThreshold, 0.4)
    }

    // MARK: - 中枢

    func testHandleAddsToInboxAndNotifiesOnce() {
        let spy = SpyNotifier()
        let center = InitiatedActionCenter(notifier: spy)
        let event = makeEvent(id: "cia_1", character: "char_1", text: "在吗")

        center.handle(event: event)
        center.handle(event: event)  // 重复推送

        XCTAssertEqual(center.inbox.count, 1, "同一条动作只入列一次")
        XCTAssertEqual(center.unreadCount, 1)
        XCTAssertEqual(spy.presented.count, 1, "重复事件不重复弹通知")
    }

    func testMergeKeepsNewestFirst() {
        let spy = SpyNotifier()
        let center = InitiatedActionCenter(notifier: spy)
        center.merge(InitiatedAction(id: "old", characterID: "c", kind: .message,
                                     payload: [:], status: .pending, triggeredAt: 100),
                     notify: false)
        center.merge(InitiatedAction(id: "new", characterID: "c", kind: .message,
                                     payload: [:], status: .pending, triggeredAt: 200),
                     notify: false)
        XCTAssertEqual(center.inbox.map(\.id), ["new", "old"])
    }

    func testResponseEventUpdatesStatusAndUnreadCount() {
        let spy = SpyNotifier()
        let center = InitiatedActionCenter(notifier: spy)
        center.handle(event: makeEvent(id: "cia_9", character: "char_9", text: "回来啦"))
        XCTAssertEqual(center.unreadCount, 1)

        center.handle(event: WebSocketEvent(
            id: nil,
            type: "character.initiated_response",
            ts: nil,
            data: .object([
                "action_id": .string("cia_9"),
                "status": .string("accepted"),
                "user_response": .string("accepted"),
            ])
        ))

        XCTAssertEqual(center.inbox.first?.statusValue, .accepted)
        XCTAssertEqual(center.unreadCount, 0)
    }

    func testNotificationsDisabledSkipsPresent() {
        let spy = SpyNotifier()
        let center = InitiatedActionCenter(notifier: spy)
        center.merge(InitiatedAction(id: "a", characterID: "c", kind: .message,
                                     payload: [:], status: .pending, triggeredAt: 1),
                     notify: false)
        // 关掉通知后新事件不弹
        let disabledCenter = InitiatedActionCenter(notifier: spy)
        disabledCenter.setNotificationsEnabledLocally(false)
        disabledCenter.handle(event: makeEvent(id: "b", character: "c", text: "嗨"))
        XCTAssertTrue(spy.presented.isEmpty)
    }

    func testMarkAllReadClearsBadge() {
        let spy = SpyNotifier()
        let center = InitiatedActionCenter(notifier: spy)
        center.handle(event: makeEvent(id: "x", character: "c", text: "1"))
        center.handle(event: makeEvent(id: "y", character: "c", text: "2"))
        XCTAssertEqual(center.unreadCount, 2)
        center.markAllRead()
        XCTAssertEqual(center.unreadCount, 0)
    }

    // MARK: - 工具

    private func makeEvent(id: String, character: String, text: String) -> WebSocketEvent {
        WebSocketEvent(
            id: nil,
            type: "character.initiated_action",
            ts: 1718000000,
            data: .object([
                "action_id": .string(id),
                "character_id": .string(character),
                "kind": .string("message"),
                "status": .string("pending"),
                "payload": .object(["text": .string(text)]),
            ])
        )
    }
}

/// 通知呈现的测试替身
@MainActor
final class SpyNotifier: InitiatedNotifying {
    var presented: [InitiatedAction] = []
    var requestedAuthorization = false

    func requestAuthorization() async {
        requestedAuthorization = true
    }

    func present(_ action: InitiatedAction) {
        presented.append(action)
    }
}
