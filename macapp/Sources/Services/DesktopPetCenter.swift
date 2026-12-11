import Foundation
import AppKit
import SwiftUI
import CoreGraphics

// MARK: - API（A8）

extension APIClient {

    func listDesktopPets(activeOnly: Bool? = nil) async throws -> [DesktopPet] {
        var query: [URLQueryItem] = []
        if let activeOnly {
            query.append(URLQueryItem(name: "is_active", value: activeOnly ? "true" : "false"))
        }
        let page: ListEnvelope<DesktopPet> = try await get("/v1/xijian/desktop/pets", query: query)
        return page.data
    }

    func createDesktopPet(characterID: String, canFly: Bool, canInteract: Bool,
                          spawnX: Double, spawnY: Double) async throws -> DesktopPet {
        struct Body: Encodable {
            let character_id: String
            let can_fly: Bool
            let can_interact: Bool
            let spawn_x: Double
            let spawn_y: Double
            let is_active: Bool
        }
        return try await post("/v1/xijian/desktop/pets",
                              body: Body(character_id: characterID, can_fly: canFly,
                                         can_interact: canInteract, spawn_x: spawnX,
                                         spawn_y: spawnY, is_active: true))
    }

    func updateDesktopPet(id: String, changes: [String: JSONValue]) async throws -> DesktopPet {
        try await patch("/v1/xijian/desktop/pets/\(id)", body: changes)
    }

    func setDesktopPetActive(id: String, active: Bool) async throws -> DesktopPet {
        try await post("/v1/xijian/desktop/pets/\(id)/\(active ? "activate" : "deactivate")")
    }

    func deleteDesktopPet(id: String) async throws {
        struct Resp: Decodable { let deleted: Bool? }
        let _: Resp = try await delete("/v1/xijian/desktop/pets/\(id)")
    }

    @discardableResult
    func logPetAction(petID: String, kind: String, payload: [String: JSONValue] = [:]) async throws -> PetActionEntry {
        struct Body: Encodable {
            let action_kind: String
            let payload: [String: JSONValue]
        }
        return try await post("/v1/xijian/desktop/pets/\(petID)/actions",
                              body: Body(action_kind: kind, payload: payload))
    }

    func listPetActions(petID: String? = nil, limit: Int = 50) async throws -> [PetActionEntry] {
        let path = petID.map { "/v1/xijian/desktop/pets/\($0)/actions" }
            ?? "/v1/xijian/desktop/actions"
        struct Page: Decodable { let entries: [PetActionEntry] }
        let page: Page = try await get(path, query: [URLQueryItem(name: "limit", value: String(limit))])
        return page.entries
    }

    func listDynamicWallpapers() async throws -> [DynamicWallpaper] {
        let page: ListEnvelope<DynamicWallpaper> = try await get("/v1/xijian/desktop/wallpapers")
        return page.data
    }

    func createDynamicWallpaper(characterID: String, worldID: String?,
                                envSettings: [String: JSONValue]?) async throws -> DynamicWallpaper {
        struct Body: Encodable {
            let character_id: String
            let world_id: String?
            let env_settings: [String: JSONValue]?
            let is_active: Bool
        }
        return try await post("/v1/xijian/desktop/wallpapers",
                              body: Body(character_id: characterID, world_id: worldID,
                                         env_settings: envSettings, is_active: false))
    }

    func setDynamicWallpaperActive(id: String, active: Bool) async throws -> DynamicWallpaper {
        try await post("/v1/xijian/desktop/wallpapers/\(id)/\(active ? "activate" : "deactivate")")
    }

    func deleteDynamicWallpaper(id: String) async throws {
        struct Resp: Decodable { let deleted: Bool? }
        let _: Resp = try await delete("/v1/xijian/desktop/wallpapers/\(id)")
    }
}

// MARK: - 桌宠中枢

/// A8 客户端的运行中枢：把服务端的桌宠 / 壁纸记录变成真实窗口。
///
/// 服务端负责记录与审计（`/v1/xijian/desktop/*`），客户端负责显示与注入。
/// 写类动作（鼠标 / 键盘 / 移窗）只在该角色没有活动壁纸时执行（AC-4），
/// 执行前要求辅助功能权限，执行后必须回写审计（AC-2）。
@MainActor
public final class DesktopPetCenter: ObservableObject {

    public static let shared = DesktopPetCenter()

    // MARK: 状态

    @Published public private(set) var pets: [DesktopPet] = []
    @Published public private(set) var wallpapers: [DynamicWallpaper] = []
    @Published public private(set) var recentActions: [PetActionEntry] = []
    @Published public private(set) var isAttached = false
    @Published public private(set) var lastError: String?
    /// 辅助功能权限（注入鼠标事件的前提）
    @Published public private(set) var hasAccessibilityPermission = false

    // MARK: 内部

    private var client: APIClient?
    private var characterNames: [String: String] = [:]
    private var petWindows: [String: DesktopPetWindow] = [:]
    private var petWanderers: [String: PetWanderer] = [:]
    private var wallpaperWindow: DesktopWallpaperWindow?
    private var tickTimer: Timer?
    private var interactionTimer: Timer?
    private var lastPointer: CGPoint?

    private init() {}

    // MARK: 生命周期

    public func attach(baseURL: URL, token: String) {
        detach()
        client = APIClient(baseURL: baseURL, token: token)
        isAttached = true
        hasAccessibilityPermission = AXIsProcessTrusted()
        Task {
            await refresh()
            startTimers()
        }
    }

    public func detach() {
        tickTimer?.invalidate(); tickTimer = nil
        interactionTimer?.invalidate(); interactionTimer = nil
        closeAllWindows()
        client = nil
        isAttached = false
    }

    /// 拉取服务端记录并同步窗口
    func refresh() async {
        guard let client else { return }
        do {
            let fetchedPets = try await client.listDesktopPets()
            let fetchedWallpapers = try await client.listDynamicWallpapers()
            let characters = (try? await client.listCharacters()) ?? []
            characterNames = Dictionary(uniqueKeysWithValues: characters.map { ($0.id, $0.displayName) })

            pets = fetchedPets.map { pet in
                var copy = pet
                copy.characterName = characterNames[pet.characterID]
                return copy
            }
            wallpapers = fetchedWallpapers.map { wallpaper in
                var copy = wallpaper
                copy.characterName = characterNames[wallpaper.characterID]
                return copy
            }
            syncWindows()
            recentActions = (try? await client.listPetActions(limit: 50)) ?? recentActions
            lastError = nil
        } catch {
            lastError = loc("桌面同步失败：%@", error.localizedDescription)
        }
    }

    // MARK: 对外的操作

    /// 把某个角色放上桌面（已有记录就复用）
    func addPet(for character: CharacterInfo) async {
        guard let client else { return }
        do {
            let existing = pets.first { $0.characterID == character.id }
            let pet: DesktopPet
            if let existing {
                pet = try await client.setDesktopPetActive(id: existing.id, active: true)
            } else {
                let screen = NSScreen.main?.visibleFrame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
                pet = try await client.createDesktopPet(
                    characterID: character.id,
                    canFly: false,
                    canInteract: false,
                    spawnX: Double(screen.midX),
                    spawnY: Double(screen.minY + 80)
                )
            }
            var copy = pet
            copy.characterName = character.displayName
            if let index = pets.firstIndex(where: { $0.id == copy.id }) {
                pets[index] = copy
            } else {
                pets.append(copy)
            }
            syncWindows()
            lastError = nil
        } catch {
            lastError = loc("添加桌宠失败：%@", error.localizedDescription)
        }
    }

    func setPetActive(_ pet: DesktopPet, active: Bool) async {
        guard let client else { return }
        do {
            let updated = try await client.setDesktopPetActive(id: pet.id, active: active)
            replace(updated)
            syncWindows()
        } catch {
            lastError = loc("切换桌宠失败：%@", error.localizedDescription)
        }
    }

    func updatePet(_ pet: DesktopPet, canFly: Bool? = nil, canInteract: Bool? = nil) async {
        guard let client else { return }
        var patch: [String: JSONValue] = [:]
        if let canFly { patch["can_fly"] = .bool(canFly) }
        if let canInteract { patch["can_interact"] = .bool(canInteract) }
        guard !patch.isEmpty else { return }
        do {
            let updated = try await client.updateDesktopPet(id: pet.id, changes: patch)
            replace(updated)
            if let window = petWindows[pet.id] {
                window.viewModel.canFly = updated.canFly
                window.viewModel.canInteract = updated.canInteract
            }
            lastError = nil
        } catch {
            lastError = loc("保存桌宠设置失败：%@", error.localizedDescription)
        }
    }

    func removePet(_ pet: DesktopPet) async {
        guard let client else { return }
        do {
            try await client.deleteDesktopPet(id: pet.id)
            pets.removeAll { $0.id == pet.id }
            petWindows[pet.id]?.close()
            petWindows[pet.id] = nil
            petWanderers[pet.id] = nil
        } catch {
            lastError = loc("删除桌宠失败：%@", error.localizedDescription)
        }
    }

    /// 按角色 ID 启用壁纸：界面上的「启用」按钮不该依赖本地角色列表是否加载好。
    func activateWallpaper(characterID: String) async {
        guard let client else { return }
        do {
            let existing = wallpapers.first { $0.characterID == characterID }
            let record: DynamicWallpaper
            if let existing {
                record = try await client.setDynamicWallpaperActive(id: existing.id, active: true)
            } else {
                let created = try await client.createDynamicWallpaper(
                    characterID: characterID, worldID: nil, envSettings: nil)
                record = try await client.setDynamicWallpaperActive(id: created.id, active: true)
            }
            var copy = record
            copy.isActive = true
            if let index = wallpapers.firstIndex(where: { $0.id == copy.id }) {
                wallpapers[index] = copy
            } else {
                wallpapers.append(copy)
            }
            if let pet = pets.first(where: { $0.characterID == characterID }),
               let window = petWindows[pet.id] {
                window.orderOut(nil)
            }
            syncWallpaperWindow()
            syncWindows()
            lastError = nil
        } catch {
            lastError = loc("启用动态壁纸失败：%@", error.localizedDescription)
        }
    }

    /// 把角色设为动态壁纸（同一角色已有记录就复用）
    func activateWallpaper(for character: CharacterInfo) async {
        guard let client else { return }
        do {
            let existing = wallpapers.first { $0.characterID == character.id }
            let record: DynamicWallpaper
            if let existing {
                record = try await client.setDynamicWallpaperActive(id: existing.id, active: true)
            } else {
                record = try await client.createDynamicWallpaper(
                    characterID: character.id, worldID: nil, envSettings: nil)
                _ = try await client.setDynamicWallpaperActive(id: record.id, active: true)
            }
            var copy = record
            copy.characterName = character.displayName
            copy.isActive = true
            if let index = wallpapers.firstIndex(where: { $0.id == copy.id }) {
                wallpapers[index] = copy
            } else {
                wallpapers.append(copy)
            }
            // AC-4：同一角色的桌宠写操作被禁用，客户端同步隐藏宠物窗口
            if let pet = pets.first(where: { $0.characterID == character.id }),
               let window = petWindows[pet.id] {
                window.orderOut(nil)
            }
            syncWallpaperWindow()
            lastError = nil
        } catch {
            lastError = loc("启用动态壁纸失败：%@", error.localizedDescription)
        }
    }

    func deactivateWallpaper(_ wallpaper: DynamicWallpaper) async {
        guard let client else { return }
        do {
            let updated = try await client.setDynamicWallpaperActive(id: wallpaper.id, active: false)
            // 留一条「未启用」记录，否则这一行从列表消失、也没法再打开
            var copy = updated
            copy.isActive = false
            if let index = wallpapers.firstIndex(where: { $0.id == copy.id }) {
                wallpapers[index] = copy
            } else {
                wallpapers.append(copy)
            }
            syncWallpaperWindow()
            syncWindows()
        } catch {
            lastError = loc("关闭动态壁纸失败：%@", error.localizedDescription)
        }
    }

    /// 打开系统设置里「辅助功能」面板（用户手动授权后回来刷新）
    func requestAccessibilityPermission() {
        hasAccessibilityPermission = AXIsProcessTrusted()
        if !hasAccessibilityPermission {
            let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")!
            NSWorkspace.shared.open(url)
        }
    }

    // MARK: 窗口

    private func syncWindows() {
        for pet in pets where pet.isActive {
            showPetWindow(for: pet)
        }
        for (id, window) in petWindows where !pets.contains(where: { $0.id == id && $0.isActive }) {
            window.orderOut(nil)
        }
        syncWallpaperWindow()
    }

    private func showPetWindow(for pet: DesktopPet) {
        // AC-4：壁纸激活时该角色的桌宠不显示也不执行
        if wallpapers.contains(where: { $0.characterID == pet.characterID && $0.isActive }) {
            petWindows[pet.id]?.orderOut(nil)
            return
        }
        if let window = petWindows[pet.id] {
            window.viewModel.name = pet.displayName
            window.viewModel.colorSeed = pet.characterID
            window.viewModel.canFly = pet.canFly
            window.viewModel.canInteract = pet.canInteract
            window.orderFrontRegardless()
            return
        }
        let window = DesktopPetWindow(pet: pet, name: pet.displayName)
        petWindows[pet.id] = window
        petWanderers[pet.id] = PetWanderer(
            position: CGPoint(x: pet.spawnX, y: pet.spawnY)
        )
        window.orderFrontRegardless()
    }

    private func syncWallpaperWindow() {
        guard let active = wallpapers.first(where: { $0.isActive }) else {
            wallpaperWindow?.orderOut(nil)
            wallpaperWindow = nil
            return
        }
        if wallpaperWindow == nil {
            wallpaperWindow = DesktopWallpaperWindow(wallpaper: active)
        }
        wallpaperWindow?.viewModel.name = active.characterName ?? active.characterID
        wallpaperWindow?.viewModel.colorSeed = active.characterID
        wallpaperWindow?.orderFrontRegardless()
    }

    private func closeAllWindows() {
        petWindows.values.forEach { $0.close() }
        petWindows.removeAll()
        petWanderers.removeAll()
        wallpaperWindow?.close()
        wallpaperWindow = nil
    }

    private func replace(_ pet: DesktopPet) {
        var copy = pet
        copy.characterName = pet.characterName ?? characterNames[pet.characterID]
        if let index = pets.firstIndex(where: { $0.id == pet.id }) {
            pets[index] = copy
        } else {
            pets.append(copy)
        }
    }

    // MARK: 定时器

    private func startTimers() {
        tickTimer?.invalidate()
        tickTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.tick() }
        }
        // 捣乱：每 45 秒掷一次骰子，命中概率很低，避免打扰
        interactionTimer?.invalidate()
        interactionTimer = Timer.scheduledTimer(withTimeInterval: 45, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.maybeMischief() }
        }
        RunLoop.main.add(tickTimer!, forMode: .common)
        RunLoop.main.add(interactionTimer!, forMode: .common)
    }

    private func tick() {
        let screen = NSScreen.main?.visibleFrame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        for (petID, window) in petWindows {
            guard window.isVisible, var wanderer = petWanderers[petID] else { continue }
            let size = window.frame.size
            // 让宠物在可见区域内活动：窗口原点 = 位置 - 半个窗口
            let bounds = CGRect(x: screen.minX, y: screen.minY,
                                width: max(1, screen.width - size.width),
                                height: max(1, screen.height - size.height))
            var rng = SystemRandomNumberGenerator()
            let point = wanderer.tick(in: bounds, canFly: window.viewModel.canFly, rng: &rng)
            petWanderers[petID] = wanderer
            window.setFrameOrigin(NSPoint(x: point.x, y: point.y))
            window.viewModel.isWalking = true
        }
    }

    /// 偶尔「捣乱」：在宠物位置点一下鼠标，并写审计。条件严格，默认几乎不发生。
    private func maybeMischief() async {
        guard let client, hasAccessibilityPermission else { return }
        let eligible = pets.filter { pet in
            pet.isActive && pet.canInteract
                && !wallpapers.contains(where: { $0.characterID == pet.characterID && $0.isActive })
                && petWindows[pet.id]?.isVisible == true
        }
        guard let pet = eligible.randomElement(), let window = petWindows[pet.id] else { return }
        guard Double.random(in: 0...1) < 0.15 else { return }

        let origin = window.frame.origin
        let point = CGPoint(x: origin.x + window.frame.width / 2,
                            y: origin.y + window.frame.height / 2)
        // CoreGraphics 的 y 轴与 Cocoa 相反
        let screenHeight = NSScreen.screens.first?.frame.height ?? 900
        let cgPoint = CGPoint(x: point.x, y: screenHeight - point.y)

        let source = CGEventSource(stateID: .hidSystemState)
        let move = CGEvent(mouseEventSource: source, mouseType: .mouseMoved,
                           mouseCursorPosition: cgPoint, mouseButton: .left)
        move?.post(tap: .cghidEventTap)
        let click = CGEvent(mouseEventSource: source, mouseType: .leftMouseDown,
                            mouseCursorPosition: cgPoint, mouseButton: .left)
        click?.post(tap: .cghidEventTap)
        let up = CGEvent(mouseEventSource: source, mouseType: .leftMouseUp,
                         mouseCursorPosition: cgPoint, mouseButton: .left)
        up?.post(tap: .cghidEventTap)

        window.viewModel.playWave()
        _ = try? await client.logPetAction(
            petID: pet.id,
            kind: "mouse_click",
            payload: ["x": .number(Double(cgPoint.x)), "y": .number(Double(cgPoint.y))]
        )
        recentActions = (try? await client.listPetActions(limit: 50)) ?? recentActions
    }
}

// MARK: - 宠物窗口

/// 桌宠窗口：无边框、透明、置顶、可在所有桌面出现且不抢焦点。
final class DesktopPetWindow: NSPanel {

    let viewModel: DesktopPetViewModel

    init(pet: DesktopPet, name: String) {
        let vm = DesktopPetViewModel(name: name, colorSeed: pet.characterID,
                                     canFly: pet.canFly, canInteract: pet.canInteract)
        viewModel = vm
        super.init(contentRect: CGRect(x: pet.spawnX, y: pet.spawnY, width: 120, height: 120),
                   styleMask: [.borderless, .nonactivatingPanel],
                   backing: .buffered,
                   defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        level = .statusBar
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        isMovableByWindowBackground = false
        hidesOnDeactivate = false
        contentView = NSHostingView(rootView: DesktopPetBodyView(viewModel: vm))
    }

    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

/// 桌面壁纸窗口：位于桌面图标之下，不接收鼠标事件。
final class DesktopWallpaperWindow: NSWindow {

    let viewModel: DesktopWallpaperViewModel

    init(wallpaper: DynamicWallpaper) {
        let vm = DesktopWallpaperViewModel(
            name: wallpaper.characterName ?? wallpaper.characterID,
            colorSeed: wallpaper.characterID
        )
        viewModel = vm
        let screen = NSScreen.main?.frame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        super.init(contentRect: screen,
                   styleMask: [.borderless],
                   backing: .buffered,
                   defer: false)
        isOpaque = true
        backgroundColor = .black
        hasShadow = false
        ignoresMouseEvents = true
        isReleasedWhenClosed = false
        let desktopLevel = Int(CGWindowLevelForKey(.desktopWindow))
        level = NSWindow.Level(rawValue: desktopLevel + 1)
        collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
        contentView = NSHostingView(rootView: DesktopWallpaperView(viewModel: vm))
    }

    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}
