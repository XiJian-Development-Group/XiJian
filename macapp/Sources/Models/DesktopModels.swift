import Foundation
import CoreGraphics

// MARK: - A8 桌宠 / 动态壁纸

/// 桌宠记录（`/v1/xijian/desktop/pets`）。
public struct DesktopPet: Codable, Identifiable, Hashable {
    public let id: String
    public let characterID: String
    public var name: String?
    public var canFly: Bool
    public var canInteract: Bool
    public var spawnX: Double
    public var spawnY: Double
    public var isActive: Bool
    /// 客户端用角色列表补齐
    public var characterName: String?

    enum CodingKeys: String, CodingKey {
        case id
        case characterID = "character_id"
        case name
        case canFly = "can_fly"
        case canInteract = "can_interact"
        case spawnX = "spawn_x"
        case spawnY = "spawn_y"
        case isActive = "is_active"
    }

    public var displayName: String { name ?? characterName ?? characterID }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        characterID = try c.decodeIfPresent(String.self, forKey: .characterID) ?? ""
        name = try c.decodeIfPresent(String.self, forKey: .name)
        canFly = try c.decodeIfPresent(Bool.self, forKey: .canFly) ?? false
        canInteract = try c.decodeIfPresent(Bool.self, forKey: .canInteract) ?? false
        spawnX = try c.decodeIfPresent(Double.self, forKey: .spawnX) ?? 0
        spawnY = try c.decodeIfPresent(Double.self, forKey: .spawnY) ?? 0
        isActive = try c.decodeIfPresent(Bool.self, forKey: .isActive) ?? true
        characterName = nil
    }

    public init(id: String, characterID: String, name: String? = nil,
                canFly: Bool = false, canInteract: Bool = false,
                spawnX: Double = 0, spawnY: Double = 0, isActive: Bool = true,
                characterName: String? = nil) {
        self.id = id
        self.characterID = characterID
        self.name = name
        self.canFly = canFly
        self.canInteract = canInteract
        self.spawnX = spawnX
        self.spawnY = spawnY
        self.isActive = isActive
        self.characterName = characterName
    }
}

/// 动态壁纸记录（`/v1/xijian/desktop/wallpapers`）。
public struct DynamicWallpaper: Codable, Identifiable, Hashable {
    public let id: String
    public let characterID: String
    public var worldID: String?
    public var canLayout: Bool
    public var isActive: Bool
    public var envSettings: [String: JSONValue]?
    public var characterName: String?

    enum CodingKeys: String, CodingKey {
        case id
        case characterID = "character_id"
        case worldID = "world_id"
        case canLayout = "can_layout"
        case isActive = "is_active"
        case envSettings = "env_settings"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        characterID = try c.decodeIfPresent(String.self, forKey: .characterID) ?? ""
        worldID = try c.decodeIfPresent(String.self, forKey: .worldID)
        canLayout = try c.decodeIfPresent(Bool.self, forKey: .canLayout) ?? true
        isActive = try c.decodeIfPresent(Bool.self, forKey: .isActive) ?? false
        envSettings = try? c.decodeIfPresent([String: JSONValue].self, forKey: .envSettings)
        characterName = nil
    }
}

/// 宠物动作审计条目（`/v1/xijian/desktop/actions`，AC-2）。
public struct PetActionEntry: Codable, Identifiable, Hashable {
    public let id: String
    public let petID: String
    public let characterID: String?
    public let actionKind: String
    public let payload: [String: JSONValue]?
    public let createdAt: Double?

    enum CodingKeys: String, CodingKey {
        case id
        case petID = "pet_id"
        case characterID = "character_id"
        case actionKind = "action_kind"
        case payload
        case createdAt = "created_at"
    }

    public var actionLabel: String {
        switch actionKind {
        case "mouse_click": return loc("点击鼠标")
        case "key_input": return loc("键盘输入")
        case "keyboard_key": return loc("按键")
        case "window_move": return loc("移动窗口")
        case "app_launch": return loc("打开应用")
        case "browser_open": return loc("打开网页")
        default: return actionKind
        }
    }
}

// MARK: - 走动模型（纯逻辑，可单测）

/// 桌宠自主移动的数学模型。位置是窗口左上角（屏幕坐标，y 向下）。
///
/// - 每次 `tick` 随机扰动方向并前进一小步；
/// - 碰到边界反向（速度分量取反），保证永远落在 `bounds` 内；
/// - `canFly` 为假时只在下半屏活动（走路贴地），为真时全屏漂移。
public struct PetWanderer {
    public private(set) var position: CGPoint
    public private(set) var velocity: CGVector
    /// 每步最大位移（点）
    public var speed: CGFloat = 26

    public init(position: CGPoint, velocity: CGVector = CGVector(dx: 6, dy: -3)) {
        self.position = position
        self.velocity = velocity
    }

    /// 走一步，返回新位置（并保证在 bounds 内）。
    @discardableResult
    public mutating func tick(in bounds: CGRect,
                              canFly: Bool,
                              randomJitter: Bool = true,
                              rng: inout some RandomNumberGenerator) -> CGPoint {
        let allowed = canFly
            ? bounds
            : CGRect(x: bounds.minX, y: bounds.midY,
                     width: bounds.width, height: bounds.height - bounds.midY)
        if randomJitter {
            let jitterX = CGFloat(Double.random(in: -3...3, using: &rng))
            let jitterY = CGFloat(Double.random(in: -2...2, using: &rng))
            velocity = CGVector(dx: clampSpeed(velocity.dx + jitterX),
                                dy: clampSpeed(velocity.dy + jitterY))
        }
        var next = CGPoint(x: position.x + velocity.dx,
                           y: position.y + velocity.dy)
        if next.x < allowed.minX {
            next.x = allowed.minX
            velocity.dx = abs(velocity.dx)
        } else if next.x > allowed.maxX {
            next.x = allowed.maxX
            velocity.dx = -abs(velocity.dx)
        }
        if next.y < allowed.minY {
            next.y = allowed.minY
            velocity.dy = abs(velocity.dy)
        } else if next.y > allowed.maxY {
            next.y = allowed.maxY
            velocity.dy = -abs(velocity.dy)
        }
        position = next
        return next
    }

    private func clampSpeed(_ value: CGFloat) -> CGFloat {
        max(-speed, min(speed, value))
    }
}
