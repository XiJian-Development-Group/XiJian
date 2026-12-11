import SwiftUI
import UniformTypeIdentifiers
import AppKit

// MARK: - 引导页 / 设置页复用配置块
//
// 新人引导第二页的五个配置块独立成组件，设置页可直接复用：
// 均通过 @Environment 读取 UserProfileSettings / BackgroundSettings。

// MARK: - UI 背景配置

/// UI 背景配置：选择背景文件（图片 / GIF / 视频）、模糊开关、移除
struct BackgroundConfigSection: View {
    @Environment(BackgroundSettings.self) private var bg

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Button {
                    pickBackgroundFile()
                } label: {
                    Label(loc("选择背景文件"), systemImage: "photo.on.rectangle.angled")
                }
                if bg.kind != .none {
                    Button(role: .destructive) {
                        bg.clear()
                    } label: {
                        Label(loc("移除"), systemImage: "trash")
                    }
                }
            }
            if bg.kind != .none, let url = bg.fileURL {
                Text(url.lastPathComponent)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Toggle(loc("模糊背景"), isOn: Bindable(bg).isBlurred)
                .disabled(bg.kind == .none)
        }
    }

    /// 打开文件选择面板，按扩展名推断背景类型并应用
    private func pickBackgroundFile() {
        let panel = NSOpenPanel()
        panel.title = loc("选择背景文件")
        panel.allowedContentTypes = [
            .image, .gif, .mpeg4Movie, .quickTimeMovie,
            UTType(filenameExtension: "webp") ?? .image,
        ]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        if panel.runModal() == .OK, let url = panel.url {
            bg.apply(fileURL: url)
        }
    }
}

// MARK: - 权限配置

/// 权限配置：通知权限（请求 / 去设置开启）+ 后台活动开关
struct PermissionConfigSection: View {
    @Environment(UserProfileSettings.self) private var profile

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            // 通知权限
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(loc("通知权限"))
                        .font(.body.weight(.medium))
                    Text(loc("用于主动发起通话"))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                notificationTrailing
            }

            Divider()

            // 后台活动权限
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(loc("后台活动权限"))
                        .font(.body.weight(.medium))
                    Text(loc("用于动态壁纸、主动通话、桌宠等功能"))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Toggle("", isOn: Bindable(profile).backgroundActivityEnabled)
                    .labelsHidden()
            }
        }
    }

    /// 最近一次请求的结果（用于展示「系统未弹窗」提示）
    @State private var lastRequestResult: AppPermissions.NotificationRequestResult?

    /// 通知权限尾随控件：已授权 → 绿色状态；已拒绝 → 去设置开启；未请求 → 允许；
    /// 请求后系统未弹窗 → 提示 + 去设置开启
    @ViewBuilder
    private var notificationTrailing: some View {
        switch profile.notificationState {
        case .authorized:
            Text(loc("已授权"))
                .font(.caption)
                .foregroundStyle(.green)
        case .denied:
            Button(loc("去设置开启")) {
                AppPermissions.shared.openNotificationSystemSettings()
            }
            .font(.caption)
        case .notDetermined:
            if lastRequestResult == .systemUnavailable {
                VStack(alignment: .trailing, spacing: 4) {
                    Text(loc("未检测到系统弹窗"))
                        .font(.caption)
                        .foregroundStyle(.orange)
                    Button(loc("去设置开启")) {
                        AppPermissions.shared.openNotificationSystemSettings()
                    }
                    .font(.caption)
                }
            } else {
                Button(loc("允许")) {
                    requestNotification()
                }
                .font(.caption.weight(.medium))
            }
        }
    }

    /// 请求通知权限并刷新状态（拒绝后 UI 自动切换为「去设置开启」；
    /// 系统未弹窗时显示提示并提供手动路径）
    private func requestNotification() {
        Task {
            let result = await AppPermissions.shared.requestNotificationPermission()
            lastRequestResult = result
            await AppPermissions.shared.refreshNotificationStatus()
        }
    }
}

// MARK: - 用户名与别称

/// 用户名与别称配置：主名称 + 多个别称（可添加 / 编辑 / 删除）
struct IdentityConfigSection: View {
    @Environment(UserProfileSettings.self) private var profile

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField(loc("你的名字"), text: Bindable(profile).userName)
                .textFieldStyle(.roundedBorder)

            ForEach(profile.aliases.indices, id: \.self) { index in
                HStack(spacing: 8) {
                    TextField(loc("别称"), text: Binding(
                        get: { alias(at: index) },
                        set: { profile.updateAlias($0, at: index) }
                    ))
                    .textFieldStyle(.roundedBorder)
                    Button {
                        profile.removeAlias(at: index)
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                }
            }

            Button {
                profile.appendEmptyAlias()
            } label: {
                Label(loc("添加别称"), systemImage: "plus.circle")
                    .font(.caption)
            }
            .buttonStyle(.plain)
        }
    }

    /// 越界安全读取别称（列表行在删除动画期间可能短暂持有旧索引）
    private func alias(at index: Int) -> String {
        profile.aliases.indices.contains(index) ? profile.aliases[index] : ""
    }
}

// MARK: - 用户身份描述

/// 用户身份描述：多行文本编辑（用于向角色描述身份）
struct IdentityDescriptionSection: View {
    @Environment(UserProfileSettings.self) private var profile

    var body: some View {
        TextEditor(text: Bindable(profile).identityDescription)
            .font(.body)
            .frame(minHeight: 80)
            .padding(6)
            .background(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .fill(Color(.textBackgroundColor))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .stroke(Color.secondary.opacity(0.25), lineWidth: 1)
            )
    }
}

// MARK: - AI 功能来源

/// AI 功能来源：本地 Core / 远程 API（端点、Token、模型 ID、帮助文档）
struct AISourceConfigSection: View {
    @Environment(UserProfileSettings.self) private var profile
    /// 是否显示远程详细配置（端点/Token/模型 ID）。新人引导第二页只做二选一（U7），
    /// 详细配置收进设置页；设置页传 true 显示完整表单。
    var showsDetails: Bool = true

    /// 从服务商拉到模型列表后就换成下拉选择，没拉到就保留手填
    @State private var remoteModels: [String] = []
    @State private var isFetchingModels = false
    @State private var modelFetchError: String?
    @State private var modelFetchHint: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Picker("", selection: Bindable(profile).aiSource) {
                ForEach(UserProfileSettings.AISource.allCases) { source in
                    Text(source.displayName).tag(source)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()

            switch profile.aiSource {
            case .local:
                Label(loc("使用本地 Core；模型下载功能即将开放"), systemImage: "internaldrive")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            case .remote:
                VStack(alignment: .leading, spacing: 10) {
                    // 提供商：预置模板，选完自动填端点，也可以完全自己写
                    HStack(spacing: 8) {
                        Text(loc("提供商"))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .frame(width: 64, alignment: .leading)
                        Picker("", selection: providerBinding) {
                            Text(loc("自定义")).tag(ProviderPresets.customID)
                            Divider()
                            ForEach(ProviderPresets.all) { preset in
                                Text(preset.name).tag(preset.id)
                            }
                        }
                        .labelsHidden()
                        .pickerStyle(.menu)
                    }

                    TextField(loc("API 端点"), text: Bindable(profile).remoteEndpoint)
                        .textFieldStyle(.roundedBorder)

                    SecureField(loc("API 密钥"), text: Bindable(profile).remoteToken)
                        .textFieldStyle(.roundedBorder)
                    Text(loc("密钥只保存在本机钥匙串，不会上传。"))
                        .font(.caption2)
                        .foregroundStyle(.secondary)

                    if remoteModels.isEmpty {
                        TextField(loc("模型 ID"), text: Bindable(profile).remoteModelID)
                            .textFieldStyle(.roundedBorder)
                    } else {
                        HStack(spacing: 8) {
                            Text(loc("模型"))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .frame(width: 64, alignment: .leading)
                            Picker("", selection: Bindable(profile).remoteModelID) {
                                ForEach(remoteModels, id: \.self) { id in
                                    Text(id).tag(id)
                                }
                                Divider()
                                Text(loc("自定义")).tag("")
                            }
                            .labelsHidden()
                            .pickerStyle(.menu)
                        }
                        if profile.remoteModelID.isEmpty {
                            TextField(loc("模型 ID"), text: Bindable(profile).remoteModelID)
                                .textFieldStyle(.roundedBorder)
                        }
                    }

                    HStack(spacing: 10) {
                        Button {
                            Task { await fetchModels() }
                        } label: {
                            HStack(spacing: 6) {
                                if isFetchingModels {
                                    ProgressView().controlSize(.small)
                                }
                                Text(isFetchingModels ? loc("正在获取模型…") : loc("获取模型列表"))
                            }
                        }
                        .disabled(isFetchingModels || profile.remoteEndpoint.isEmpty)

                        if let modelFetchHint {
                            Text(modelFetchHint)
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                        if let modelFetchError {
                            Text(modelFetchError)
                                .font(.caption2)
                                .foregroundStyle(.red)
                                .lineLimit(2)
                        }
                    }

                    if let preset = currentPreset {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(loc("常见模型：%@", preset.modelHint))
                            if let note = preset.note {
                                Text(note)
                            }
                        }
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                    }

                    Button {
                        if let url = URL(string: "https://xijian.wiki.skyc8266.uk") {
                            NSWorkspace.shared.open(url)
                        }
                    } label: {
                        Label(loc("查看帮助文档"), systemImage: "questionmark.circle")
                            .font(.caption)
                    }
                    .buttonStyle(.plain)
                }
        }
    }
    }

    /// 拉模型列表：同时充当「连接测试」，失败把服务商的原因显示出来。
    private func fetchModels() async {
        isFetchingModels = true
        modelFetchError = nil
        modelFetchHint = nil
        defer { isFetchingModels = false }
        let result = await CoreManager.shared.fetchRemoteModelIDs(
            endpoint: profile.remoteEndpoint,
            apiKey: profile.remoteToken
        )
        switch result {
        case .success(let ids):
            remoteModels = ids.sorted()
            modelFetchHint = loc("已获取 %d 个模型", ids.count)
            if !ids.isEmpty, !ids.contains(profile.remoteModelID) {
                profile.remoteModelID = ids[0]
            }
            profile.applyAISourceToCore()
        case .failure(let error):
            modelFetchError = error.localizedDescription
        }
    }

    /// 当前端点对应的预置；对不上就是「自定义」
    private var currentPreset: ProviderPreset? {
        ProviderPresets.preset(forBaseURL: profile.remoteEndpoint)
    }

    private var providerBinding: Binding<String> {
        Binding(
            get: { currentPreset?.id ?? ProviderPresets.customID },
            set: { newValue in
                guard let preset = ProviderPresets.preset(for: newValue) else { return }
                profile.remoteEndpoint = preset.baseURL
                // 模型 ID 只在空的时候补一个提示值，不覆盖用户已经填的
                if profile.remoteModelID.trimmingCharacters(in: .whitespaces).isEmpty {
                    profile.remoteModelID = preset.modelHint
                }
            }
        )
    }
}
