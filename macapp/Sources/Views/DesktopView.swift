import SwiftUI
import XiJianKit

/// 桌面：桌宠与动态壁纸的管理页（规格 §A8）。
struct DesktopView: View {
    @Environment(CoreManager.self) private var core
    @ObservedObject private var center = DesktopPetCenter.shared
    @ObservedObject private var executor = DesktopActionExecutor.shared
    @State private var pendingDeletePet: DesktopPet?
    @State private var characterVM = CharacterViewModel()
    @State private var isLoading = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: XJSpacing.lg) {
                petsSection
                wallpaperSection
                desktopActionsSection
                charactersSection
                actionsSection
            }
            .padding(XJSpacing.lg)
        }
        .background(BackgroundLayerView().opacity(0.2))
        .confirmationDialog(loc("移除这个桌宠？"), isPresented: Binding(
            get: { pendingDeletePet != nil },
            set: { if !$0 { pendingDeletePet = nil } }
        ), titleVisibility: .visible) {
            Button(loc("移除"), role: .destructive) {
                if let pet = pendingDeletePet {
                    Task { await center.removePet(pet) }
                }
                pendingDeletePet = nil
            }
            Button(loc("取消"), role: .cancel) { pendingDeletePet = nil }
        } message: {
            Text(loc("桌宠窗口会一并关闭。角色本身不会被删除。"))
        }
        .task {
            isLoading = true
            await characterVM.refresh()
            if !center.isAttached, let info = core.connectionInfo {
                center.attach(baseURL: info.baseURL, token: info.token)
            } else {
                await center.refresh()
            }
            isLoading = false
        }
    }

    // MARK: 桌宠

    private var petsSection: some View {
        VStack(alignment: .leading, spacing: XJSpacing.sm) {
            sectionTitle(loc("桌宠"), icon: "pawprint.fill")
            if center.pets.isEmpty {
                emptyNote(loc("还没有角色在桌面上"))
            } else {
                ForEach(center.pets) { pet in
                    petRow(pet)
                }
            }
        }
    }

    private func petRow(_ pet: DesktopPet) -> some View {
        VStack(alignment: .leading, spacing: XJSpacing.sm) {
            HStack {
                Text(pet.displayName)
                    .font(.headline)
                Spacer()
                Toggle(loc("显示在桌面"), isOn: Binding(
                    get: { pet.isActive },
                    set: { newValue in Task { await center.setPetActive(pet, active: newValue) } }
                ))
                .toggleStyle(.switch)
                .controlSize(.small)
            }
            HStack(spacing: XJSpacing.md) {
                Toggle(loc("会飞"), isOn: Binding(
                    get: { pet.canFly },
                    set: { newValue in Task { await center.updatePet(pet, canFly: newValue) } }
                ))
                .toggleStyle(.switch)
                .controlSize(.small)

                Toggle(loc("可以捣乱"), isOn: Binding(
                    get: { pet.canInteract },
                    set: { newValue in Task { await center.updatePet(pet, canInteract: newValue) } }
                ))
                .toggleStyle(.switch)
                .controlSize(.small)

                Spacer()
                Button(role: .destructive) {
                    pendingDeletePet = pet
                } label: {
                    Image(systemName: "trash")
                }
                .buttonStyle(.borderless)
            }
            if !center.hasAccessibilityPermission {
                Label(loc("「可以捣乱」需要辅助功能权限"), systemImage: "lock.fill")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(XJSpacing.md)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: XJRadius.card, style: .continuous))
    }

    // MARK: 角色操作桌面

    private var desktopActionsSection: some View {
        VStack(alignment: .leading, spacing: XJSpacing.sm) {
            sectionTitle(loc("角色操作桌面"), icon: "cursorarrow.click.2")
            Toggle(loc("允许角色操作这台电脑"), isOn: Binding(
                get: { executor.isEnabled },
                set: { executor.isEnabled = $0; if $0 { executor.start() } else { executor.stop() } }
            ))
            .toggleStyle(.switch)
            .controlSize(.small)

            Text(loc("角色发起的开应用、打开网页、截图、键鼠输入会由服务端安全规则放行后自动执行，并记入审计日志。"))
                .font(.caption)
                .foregroundStyle(.secondary)

            HStack(spacing: XJSpacing.sm) {
                Circle()
                    .fill(executor.isRunning ? Color.green : Color.secondary)
                    .frame(width: 8, height: 8)
                Text(executor.isRunning ? loc("执行器运行中") : loc("执行器已停止"))
                    .font(.caption)
                Text(loc("已执行 %d 次", executor.executedCount))
                    .font(.caption)
                    .foregroundStyle(.secondary)

                if executor.hourlyLimit > 0 {
                    Text(loc("本小时 %d/%d", executor.hourlyUsed, executor.hourlyLimit))
                        .font(.caption)
                        .foregroundStyle(executor.hourlyUsed >= executor.hourlyLimit ? Color.orange : Color.secondary)
                }
                if executor.circuitOpen {
                    Text(loc("已熔断，等冷却结束"))
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
            }

            if !center.hasAccessibilityPermission {
                HStack(spacing: XJSpacing.sm) {
                    Label(loc("键鼠输入需要「辅助功能」权限"), systemImage: "lock.fill")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Button(loc("打开系统设置")) {
                        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
                            NSWorkspace.shared.open(url)
                        }
                    }
                    .controlSize(.small)
                }
            }

            if let error = executor.lastError {
                Text(error)
                    .font(.caption)
                    .foregroundStyle(.orange)
            }

            if !executor.recent.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(Array(executor.recent.prefix(5).enumerated()), id: \.offset) { _, line in
                        Text(line)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }
            }
        }
        .padding(XJSpacing.md)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: XJRadius.card, style: .continuous))
    }

    // MARK: 动态壁纸

    private var wallpaperSection: some View {
        VStack(alignment: .leading, spacing: XJSpacing.sm) {
            sectionTitle(loc("动态壁纸"), icon: "photo.fill")
            if center.wallpapers.isEmpty {
                emptyNote(loc("还没有启用动态壁纸"))
            } else {
                ForEach(center.wallpapers) { wallpaper in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(wallpaper.characterName ?? wallpaper.characterID)
                                .font(.headline)
                            Text(wallpaper.isActive ? loc("已启用") : loc("未启用"))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        if wallpaper.isActive {
                            Button(loc("关闭")) {
                                Task { await center.deactivateWallpaper(wallpaper) }
                            }
                        } else {
                            Button(loc("启用")) {
                                Task { await center.activateWallpaper(characterID: wallpaper.characterID) }
                            }
                        }
                    }
                    .padding(XJSpacing.md)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: XJRadius.card, style: .continuous))
                }
            }
        }
    }

    // MARK: 角色列表

    private var charactersSection: some View {
        VStack(alignment: .leading, spacing: XJSpacing.sm) {
            sectionTitle(loc("角色"), icon: "person.2.fill")
            if characterVM.characters.isEmpty {
                if let error = characterVM.errorMessage, !isLoading {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(loc("角色列表没有加载出来：%@", error))
                            .font(.caption)
                            .foregroundStyle(.red)
                        Button(loc("重试")) {
                            Task { await characterVM.refresh() }
                        }
                        .controlSize(.small)
                    }
                } else {
                    emptyNote(isLoading ? loc("正在读取角色") : loc("还没有角色"))
                }
            } else {
                ForEach(characterVM.characters) { character in
                    HStack {
                        Text(character.displayName)
                            .font(.body)
                        Spacer()
                        Button(loc("放到桌面")) {
                            Task { await center.addPet(for: character) }
                        }
                        Button(loc("设为壁纸")) {
                            Task { await center.activateWallpaper(for: character) }
                        }
                    }
                    .padding(XJSpacing.md)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: XJRadius.card, style: .continuous))
                }
            }
        }
    }

    // MARK: 审计

    private var actionsSection: some View {
        VStack(alignment: .leading, spacing: XJSpacing.sm) {
            sectionTitle(loc("动作记录"), icon: "list.bullet.rectangle")
            if center.recentActions.isEmpty {
                emptyNote(loc("还没有动作记录"))
            } else {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(center.recentActions.prefix(20)) { entry in
                        HStack {
                            Text(entry.actionLabel)
                            Spacer()
                            Text(entry.createdAt.map { Date(timeIntervalSince1970: $0).formatted(date: .omitted, time: .shortened) } ?? "")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        .font(.callout)
                    }
                }
                .padding(XJSpacing.md)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: XJRadius.card, style: .continuous))
            }
            if let error = center.lastError {
                Label(error, systemImage: "exclamationmark.triangle.fill")
                    .font(.caption)
                    .foregroundStyle(.orange)
            }
        }
    }

    // MARK: 小组件

    private func sectionTitle(_ text: String, icon: String) -> some View {
        Label(text, systemImage: icon)
            .font(.title3.bold())
    }

    private func emptyNote(_ text: String) -> some View {
        Text(text)
            .font(.callout)
            .foregroundStyle(.secondary)
            .padding(XJSpacing.md)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: XJRadius.card, style: .continuous))
    }
}
