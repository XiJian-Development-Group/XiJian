import Foundation
import Observation

/// 世界 ViewModel：世界列表、状态、转换、事件
@Observable
@MainActor
final class WorldViewModel {

    // MARK: 状态

    private(set) var worlds: [WorldInfo] = []
    private(set) var isLoading = false
    var errorMessage: String?
    var showError = false

    /// 世界状态详情
    private(set) var state: WorldStateInfo?
    /// 状态加载失败（视图据此显示重试）
    private(set) var stateLoadFailed = false

    /// A4 世界导演状态（选中世界的导演面板用）
    private(set) var director: WorldDirectorStatus?
    private(set) var isDirectorRunning = false

    private let core = CoreManager.shared

    // MARK: 列表

    func refresh() async {
        guard let client = core.makeClient() else {
            worlds = []
            return
        }
        isLoading = true
        defer { isLoading = false }
        do {
            worlds = try await client.listWorlds()
        } catch {
            presentError(error)
        }
    }

    // MARK: CRUD

    func create(name: String) async {
        guard let client = core.makeClient() else {
            presentError(loc("Core 未运行，无法创建世界。"))
            return
        }
        do {
            let world = try await client.createWorld(name: name)
            worlds.append(world)
        } catch {
            presentError(error)
        }
    }

    func delete(_ id: String) async {
        guard let client = core.makeClient() else { return }
        do {
            _ = try await client.deleteWorld(id)
            worlds.removeAll { $0.id == id }
        } catch {
            presentError(error)
        }
    }

    func switchActive(_ id: String) async {
        guard let client = core.makeClient() else { return }
        do {
            let updated = try await client.switchWorld(id)
            if let idx = worlds.firstIndex(where: { $0.id == id }) {
                worlds[idx] = updated
            }
            // 详情页用 state.is_active 决定是否显示「设为当前」，重新拉一次才同步
            await loadState(id)
        } catch {
            presentError(error)
        }
    }

    // MARK: 状态

    func loadState(_ id: String) async {
        guard let client = core.makeClient() else { return }
        do {
            state = try await client.getWorldState(id)
            stateLoadFailed = false
        } catch {
            stateLoadFailed = true
            presentError(error)
        }
    }

    func updateState(_ id: String, patch: [String: JSONValue]) async {
        guard let client = core.makeClient() else { return }
        do {
            _ = try await client.updateWorldState(id, patchBody: patch)
            await loadState(id)
        } catch {
            presentError(error)
        }
    }

    // MARK: 世界导演（A4）

    func loadDirector(_ id: String) async {
        guard let client = core.makeClient() else { return }
        do {
            director = try await client.getWorldDirector(id)
        } catch {
            presentError(error)
        }
    }

    /// 手动跑一轮导演，跑完重新拉状态（世界环境可能被改了）
    func runDirector(_ id: String) async {
        guard let client = core.makeClient() else { return }
        isDirectorRunning = true
        defer { isDirectorRunning = false }
        do {
            _ = try await client.runWorldDirector(id)
            await loadDirector(id)
            await loadState(id)
        } catch {
            presentError(error)
        }
    }

    // MARK: 转换 / 事件

    @discardableResult
    func transition(_ id: String, fromLocation: String?, toLocation: String?, transport: String?, etaSeconds: Int?) async -> Bool {
        guard let client = core.makeClient() else { return false }
        do {
            _ = try await client.transitionWorld(id, fromLocation: fromLocation, toLocation: toLocation, transport: transport, etaSeconds: etaSeconds)
            return true
        } catch {
            presentError(error)
            return false
        }
    }

    @discardableResult
    func injectEvent(_ id: String, name: String, description: String, sceneRefID: String?, priority: Int, isEnabled: Bool) async -> Bool {
        guard let client = core.makeClient() else { return false }
        do {
            _ = try await client.injectWorldEvent(id, name: name, description: description, sceneRefID: sceneRefID, priority: priority, isEnabled: isEnabled)
            return true
        } catch {
            presentError(error)
            return false
        }
    }

    // MARK: 错误

    private func presentError(_ message: String) {
        errorMessage = message
        showError = true
    }

    private func presentError(_ error: Error) {
        if let apiError = error as? APIError {
            presentError(apiError.message)
        } else {
            presentError(error.localizedDescription)
        }
    }
}
