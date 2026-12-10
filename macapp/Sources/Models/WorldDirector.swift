import Foundation
import XiJianKit

/// A4 世界导演：调度状态 + 最近几轮决策。
struct WorldDirectorStatus: Decodable {
    struct Scheduler: Decodable {
        let running: Bool
        let enabledByEnv: Bool?

        enum CodingKeys: String, CodingKey {
            case running
            case enabledByEnv = "enabled_by_env"
        }
    }

    struct Decision: Decodable {
        let at: Double?
        let applied: [String: JSONValue]?
        let note: String?
        let error: String?
        let raw: String?
    }

    let scheduler: Scheduler
    let intervalHintS: Double?
    let weatherValues: [String]
    let history: [Decision]

    enum CodingKeys: String, CodingKey {
        case scheduler
        case intervalHintS = "interval_hint_s"
        case weatherValues = "weather_values"
        case history
    }
}

extension APIClient {
    /// 导演的调度状态与最近决策
    func getWorldDirector(_ worldID: String) async throws -> WorldDirectorStatus {
        try await get("/v1/xijian/worlds/\(worldID)/director")
    }

    /// 手动跑一轮导演
    func runWorldDirector(_ worldID: String) async throws -> [String: JSONValue] {
        try await post("/v1/xijian/worlds/\(worldID)/director/run")
    }
}

/// A8 桌面动作的配额与熔断状态。
struct DesktopActionLimits: Decodable {
    struct Hourly: Decodable {
        let used: Int
        let limit: Int
        let remaining: Int?
    }

    struct Circuit: Decodable {
        let open: Bool
        let retryAfterS: Double?
        let consecutiveFailures: Int?
        let failureThreshold: Int?

        enum CodingKeys: String, CodingKey {
            case open
            case retryAfterS = "retry_after_s"
            case consecutiveFailures = "consecutive_failures"
            case failureThreshold = "failure_threshold"
        }
    }

    let hourly: Hourly
    let circuit: Circuit
}

extension APIClient {
    func getDesktopActionLimits() async throws -> DesktopActionLimits {
        try await get("/v1/xijian/mcp/limits")
    }
}
