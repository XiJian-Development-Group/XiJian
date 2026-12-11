import Foundation
import UserNotifications
import AppKit

// MARK: - API（A7）

extension APIClient {

    /// 列出主动发起动作（服务端分页信封）
    func listInitiatedActions(status: String? = nil, limit: Int = 50) async throws -> [InitiatedAction] {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let status { query.append(URLQueryItem(name: "status", value: status)) }
        let page: ListEnvelope<InitiatedAction> = try await get("/v1/xijian/initiated-actions", query: query)
        return page.data
    }

    /// 回写用户响应（accepted / declined / ignored）
    @discardableResult
    func respondInitiatedAction(id: String, response: InitiatedAction.Response) async throws -> InitiatedAction {
        struct Body: Encodable { let user_response: String }
        return try await post("/v1/xijian/initiated-actions/\(id)/respond",
                              body: Body(user_response: response.rawValue))
    }

    /// 读取通知策略（全局）
    func getInitiatedNotificationSettings() async throws -> InitiatedNotificationSettings {
        try await get("/v1/xijian/initiated-actions/notifications")
    }

    /// 更新通知策略（全局）
    func updateInitiatedNotificationSettings(enabled: Bool) async throws -> InitiatedNotificationSettings {
        struct Body: Encodable { let enabled: Bool }
        return try await patch("/v1/xijian/initiated-actions/notifications",
                               body: Body(enabled: enabled))
    }
}

// MARK: - 通知呈现抽象（测试可替换）

/// 系统通知呈现。只负责"弹出来"，不决定要不要弹（策略在服务端与本类）。
@MainActor
public protocol InitiatedNotifying: AnyObject {
    /// 请求权限（已决定则不弹系统窗）
    func requestAuthorization() async
    /// 呈现一条主动发起通知
    func present(_ action: InitiatedAction)
}

/// 基于 UNUserNotificationCenter 的默认实现。
@MainActor
public final class SystemInitiatedNotifier: InitiatedNotifying {

    public init() {}

    /// 与 AppDelegate 注册的 category 保持一致
    public static let categoryIdentifier = "xijian.initiated.action"
    public static let acceptAction = "xijian.initiated.accept"
    public static let declineAction = "xijian.initiated.decline"

    public func requestAuthorization() async {
        _ = try? await UNUserNotificationCenter.current()
            .requestAuthorization(options: [.alert, .sound, .badge])
    }

    public func present(_ action: InitiatedAction) {
        let content = UNMutableNotificationContent()
        content.title = action.displayName
        content.body = action.previewText
        content.sound = .default
        content.categoryIdentifier = Self.categoryIdentifier
        content.userInfo = [
            "action_id": action.id,
            "character_id": action.characterID,
            "kind": action.kind,
        ]
        content.threadIdentifier = "xijian.initiated.\(action.characterID)"

        let request = UNNotificationRequest(
            identifier: "xijian.initiated.\(action.id)",
            content: content,
            trigger: nil
        )
        UNUserNotificationCenter.current().add(request)
    }
}

// MARK: - 收件箱中枢

/// A7 主动发起的客户端中枢：订阅 WS、落收件箱、弹通知、回写响应。
///
/// 服务端已经完整（`/v1/xijian/initiated-actions`，含扫描线程与通知策略），
/// 这里只补客户端闭环。所有外部依赖（WS、APIClient、通知）都可注入，便于测试。
@MainActor
public final class InitiatedActionCenter: ObservableObject {

    @MainActor public static let shared = InitiatedActionCenter()

    // MARK: 状态

    /// 全部动作（新的在前）
    @Published public private(set) var inbox: [InitiatedAction] = []
    /// 未读数量（用于侧边栏角标）
    @Published public private(set) var unreadCount: Int = 0

    /// 已经看过/回过的动作 id。服务端只有 pending 状态，刷新后未读会被重新算出来，
    /// 所以本地记住看过的那些，角标就不会点完已读又回来。
    private var readIDs: Set<String> = Set(
        UserDefaults.standard.stringArray(forKey: "xijian.inbox.readIDs") ?? [])

    private var newUnread: Int {
        inbox.filter { $0.isPending && !readIDs.contains($0.id) }.count
    }
    /// 是否已连上 WS
    @Published public private(set) var isListening: Bool = false
    /// 最近一次错误（文案，直接展示）
    @Published public private(set) var lastError: String?
    /// 通知策略（全局开关）
    @Published public private(set) var notificationsEnabled: Bool = true

    // MARK: 依赖

    private var ws: WebSocketClient?
    private var client: APIClient?
    private let notifier: InitiatedNotifying
    /// 角色名缓存（服务端记录只有 id）
    private var characterNames: [String: String] = [:]
    /// 已经通知过的动作 id，避免刷新时重复弹
    private var notifiedIDs: Set<String> = []

    init(notifier: InitiatedNotifying? = nil) {
        self.notifier = notifier ?? SystemInitiatedNotifier()
    }

    // MARK: 生命周期

    /// 连接 Core 后调用：建 WS、拉一次收件箱、加载角色名与通知策略。
    public func attach(baseURL: URL, token: String) {
        detach()
        let api = APIClient(baseURL: baseURL, token: token)
        client = api

        let socket = WebSocketClient(baseURL: baseURL, token: token)
        socket.onEvent = { [weak self] event in
            self?.handle(event: event)
        }
        socket.connect()
        ws = socket
        isListening = true

        Task { [weak self] in
            await self?.refresh()
            await self?.loadCharacterNames(using: api)
            await self?.loadNotificationSettings(using: api)
        }
    }

    /// 断开（App 退出或 Core 重启前调用）
    public func detach() {
        ws?.onEvent = nil
        ws?.disconnect()
        ws = nil
        client = nil
        isListening = false
    }

    /// Core 重启后重新挂载（地址/端口可能变了）
    public func reattach(baseURL: URL, token: String) {
        attach(baseURL: baseURL, token: token)
    }

    // MARK: WS 事件

    /// 处理一条 WS 事件（测试直接调用）。
    func handle(event: WebSocketEvent) {
        switch event.type {
        case "character.initiated_action":
            guard var action = InitiatedAction(eventData: event.data) else { return }
            action.characterName = characterNames[action.characterID]
            merge(action, notify: true)

        case "character.initiated_response":
            guard let object = event.data?.objectValue,
                  let actionID = object["action_id"]?.stringValue ?? object["id"]?.stringValue
            else { return }
            if let index = inbox.firstIndex(where: { $0.id == actionID }) {
                if let status = object["status"]?.stringValue {
                    inbox[index].status = status
                }
                if let response = object["user_response"]?.stringValue {
                    inbox[index].userResponse = response
                }
                recountUnread()
            }

        default:
            break
        }
    }

    /// 合并一条动作进收件箱（按 id 去重，新的排前面）
    func merge(_ action: InitiatedAction, notify: Bool) {
        var merged = action
        if merged.characterName == nil {
            merged.characterName = characterNames[merged.characterID]
        }
        if let index = inbox.firstIndex(where: { $0.id == merged.id }) {
            inbox[index] = merged
        } else {
            inbox.insert(merged, at: 0)
            if merged.isPending { unreadCount = newUnread }
        }
        sortInbox()
        if notify, notificationsEnabled, notificationsAuthorized, !notifiedIDs.contains(merged.id) {
            notifiedIDs.insert(merged.id)
            notifier.present(merged)
        }
    }

    // MARK: 拉取

    /// 从服务端刷新收件箱（启动、Core 重启、手动刷新）
    func refresh() async {
        guard let client else { return }
        do {
            var actions = try await client.listInitiatedActions(limit: 100)
            let pendingCount = actions.filter(\.isPending).count
            for index in actions.indices {
                actions[index].characterName = characterNames[actions[index].characterID]
                notifiedIDs.insert(actions[index].id)
            }
            inbox = actions
            unreadCount = newUnread
            lastError = nil
        } catch {
            lastError = loc("收件箱加载失败：%@", error.localizedDescription)
        }
    }

    /// 回写响应（列表按钮 / 通知按钮都走这里）
    func respond(_ action: InitiatedAction, with response: InitiatedAction.Response) async {
        guard let client else {
            lastError = loc("Core 未连接")
            return
        }
        do {
            let updated = try await client.respondInitiatedAction(id: action.id, response: response)
            var merged = updated
            merged.characterName = characterNames[merged.characterID]
            if let index = inbox.firstIndex(where: { $0.id == action.id }) {
                inbox[index] = merged
            }
            recountUnread()
            lastError = nil
        } catch {
            lastError = loc("回应失败：%@", error.localizedDescription)
        }
    }

    /// 通知按钮回调入口（只有 id）
    public func respondByID(_ actionID: String, response: InitiatedAction.Response) async {
        guard let action = inbox.first(where: { $0.id == actionID }) else {
            // 收件箱还没拉到：退回服务端直接回写
            guard let client else { return }
            if let updated = try? await client.respondInitiatedAction(id: actionID, response: response) {
                merge(updated, notify: false)
            }
            return
        }
        await respond(action, with: response)
    }

    /// 全部未读标为已读（打开收件箱时调用）
    func markAllRead() {
        for action in inbox where action.isPending {
            readIDs.insert(action.id)
        }
        UserDefaults.standard.set(Array(readIDs.suffix(200)), forKey: "xijian.inbox.readIDs")
        unreadCount = 0
    }

    /// 仅切换本地缓存（测试与离线场景）
    func setNotificationsEnabledLocally(_ enabled: Bool) {
        notificationsEnabled = enabled
    }

    /// 切换通知开关（写回服务端 + 本地缓存）
    func setNotificationsEnabled(_ enabled: Bool) async {
        notificationsEnabled = enabled
        guard let client else { return }
        do {
            let settings = try await client.updateInitiatedNotificationSettings(enabled: enabled)
            notificationsEnabled = settings.enabled
        } catch {
            lastError = loc("通知设置保存失败：%@", error.localizedDescription)
        }
    }

    // MARK: 内部

    private var notificationsAuthorized: Bool = true

    private func loadCharacterNames(using api: APIClient) async {
        guard let characters = try? await api.listCharacters() else { return }
        var names: [String: String] = [:]
        for character in characters {
            names[character.id] = character.displayName
        }
        characterNames = names
        inbox = inbox.map { action in
            var copy = action
            copy.characterName = names[action.characterID]
            return copy
        }
    }

    private func loadNotificationSettings(using api: APIClient) async {
        if let settings = try? await api.getInitiatedNotificationSettings() {
            notificationsEnabled = settings.enabled
        }
        let status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
        notificationsAuthorized = status == .authorized || status == .provisional
        if status == .notDetermined {
            await notifier.requestAuthorization()
            let after = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
            notificationsAuthorized = after == .authorized || after == .provisional
        }
    }

    private func recountUnread() {
        unreadCount = newUnread
    }

    private func sortInbox() {
        inbox.sort { lhs, rhs in
            (lhs.triggeredAt ?? 0) > (rhs.triggeredAt ?? 0)
        }
    }
}
