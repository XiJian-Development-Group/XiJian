import Foundation

// MARK: - A7 主动发起动作

/// 角色主动发起的消息 / 来电（规格 §A7，服务端 `/v1/xijian/initiated-actions`）。
///
/// 服务端记录形如：
/// ```json
/// {"id":"cia_…","character_id":"char_…","kind":"message|voice_call",
///  "payload":{...},"status":"pending|sent|accepted|declined|ignored",
///  "triggered_at":1718000000,"user_response":null,"responded_at":null}
/// ```
/// WS 事件 `character.initiated_action` 的 data 用 `action_id` 当主键，
/// 解码时两种字段名都认。
public struct InitiatedAction: Codable, Identifiable, Hashable {

    // MARK: 枚举

    public enum Kind: String, Codable {
        case message
        case voiceCall = "voice_call"

        public var label: String {
            switch self {
            case .message: return loc("消息")
            case .voiceCall: return loc("通话")
            }
        }

        public var icon: String {
            switch self {
            case .message: return "bubble.left.fill"
            case .voiceCall: return "phone.fill"
            }
        }
    }

    public enum Status: String, Codable {
        case pending
        case sent
        case accepted
        case declined
        case ignored
    }

    /// 用户可以回写的三种响应（与服务端 `ALL_RESPONSES` 对齐）
    public enum Response: String, CaseIterable, Codable {
        case accepted
        case declined
        case ignored

        public var label: String {
            switch self {
            case .accepted: return loc("接受")
            case .declined: return loc("拒绝")
            case .ignored: return loc("忽略")
            }
        }
    }

    // MARK: 字段

    public let id: String
    public let characterID: String
    public let kind: String
    public var payload: [String: JSONValue]
    public var status: String
    public var userResponse: String?
    public let triggeredAt: Double?
    /// 角色显示名（客户端用角色列表补齐，服务端记录里没有）
    public var characterName: String?

    enum CodingKeys: String, CodingKey {
        case id
        case actionID = "action_id"
        case characterID = "character_id"
        case kind
        case payload
        case status
        case userResponse = "user_response"
        case triggeredAt = "triggered_at"
    }

    // MARK: 便捷访问

    public var kindValue: Kind { Kind(rawValue: kind) ?? .message }
    public var statusValue: Status { Status(rawValue: status) ?? .pending }

    /// 还能接受/拒绝的状态
    public var isPending: Bool { statusValue == .pending || statusValue == .sent }

    public var displayName: String { characterName ?? characterID }

    /// 通知与列表里的一句话预览
    public var previewText: String {
        for key in ["text", "message", "content", "title"] {
            if let value = payload[key]?.stringValue,
               !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return value
            }
        }
        return kindValue == .voiceCall ? loc("想和你通话") : loc("想和你聊几句")
    }

    public var statusLabel: String {
        switch statusValue {
        case .pending, .sent: return loc("等待回应")
        case .accepted: return loc("已接受")
        case .declined: return loc("已拒绝")
        case .ignored: return loc("已忽略")
        }
    }

    public var triggeredDate: Date? {
        guard let triggeredAt else { return nil }
        return Date(timeIntervalSince1970: triggeredAt)
    }

    // MARK: 解码

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        if let plain = try c.decodeIfPresent(String.self, forKey: .id) {
            id = plain
        } else if let fromEvent = try c.decodeIfPresent(String.self, forKey: .actionID) {
            id = fromEvent
        } else {
            throw DecodingError.keyNotFound(
                CodingKeys.id,
                DecodingError.Context(codingPath: decoder.codingPath,
                                      debugDescription: "缺少 id / action_id")
            )
        }
        characterID = try c.decodeIfPresent(String.self, forKey: .characterID) ?? ""
        kind = try c.decodeIfPresent(String.self, forKey: .kind) ?? Kind.message.rawValue
        payload = (try? c.decodeIfPresent([String: JSONValue].self, forKey: .payload)) ?? [:]
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? Status.pending.rawValue
        userResponse = try c.decodeIfPresent(String.self, forKey: .userResponse)
        triggeredAt = try c.decodeIfPresent(Double.self, forKey: .triggeredAt)
        characterName = nil
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(characterID, forKey: .characterID)
        try c.encode(kind, forKey: .kind)
        try c.encode(payload, forKey: .payload)
        try c.encode(status, forKey: .status)
        try c.encodeIfPresent(userResponse, forKey: .userResponse)
        try c.encodeIfPresent(triggeredAt, forKey: .triggeredAt)
    }

    /// 从 WS 事件的 data 对象构造（字段用 `action_id`）
    public init?(eventData: JSONValue?) {
        guard let object = eventData?.objectValue,
              let data = try? JSONEncoder().encode(object),
              let decoded = try? JSONDecoder().decode(InitiatedAction.self, from: data)
        else { return nil }
        self = decoded
    }

    /// 直接构造（测试与本地乐观更新用）
    public init(id: String,
         characterID: String,
         kind: Kind,
         payload: [String: JSONValue],
         status: Status,
         userResponse: String? = nil,
         triggeredAt: Double? = nil,
         characterName: String? = nil) {
        self.id = id
        self.characterID = characterID
        self.kind = kind.rawValue
        self.payload = payload
        self.status = status.rawValue
        self.userResponse = userResponse
        self.triggeredAt = triggeredAt
        self.characterName = characterName
    }
}

// MARK: - 通知策略（服务端 `/initiated-actions/notifications`）

/// 主动发起的通知设置。全局记录键为 `__global__`，每角色记录用 character_id。
public struct InitiatedNotificationSettings: Codable, Hashable {
    public var enabled: Bool
    public var kind: String?
    public var cooldownSeconds: Double?
    public var maxPerHour: Int?
    public var emotionThreshold: Double?
    public var lastTriggeredAt: Double?

    enum CodingKeys: String, CodingKey {
        case enabled
        case kind
        case cooldownSeconds = "cooldown_seconds"
        case maxPerHour = "max_per_hour"
        case emotionThreshold = "emotion_threshold"
        case lastTriggeredAt = "last_triggered_at"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        enabled = try c.decodeIfPresent(Bool.self, forKey: .enabled) ?? true
        kind = try c.decodeIfPresent(String.self, forKey: .kind)
        cooldownSeconds = try c.decodeIfPresent(Double.self, forKey: .cooldownSeconds)
        maxPerHour = try c.decodeIfPresent(Int.self, forKey: .maxPerHour)
        emotionThreshold = try c.decodeIfPresent(Double.self, forKey: .emotionThreshold)
        lastTriggeredAt = try c.decodeIfPresent(Double.self, forKey: .lastTriggeredAt)
    }
}
