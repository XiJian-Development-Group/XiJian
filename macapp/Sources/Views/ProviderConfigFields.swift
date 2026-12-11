import SwiftUI

/// 远程服务商的三件套：提供商、端点与密钥、模型。
///
/// 欢迎页与设置里的「AI 后端」共用同一块界面，别再各写一套 —— 之前设置里
/// 只能手填 Base URL，欢迎页却能挑提供商，两边行为对不上。
struct ProviderConfigFields: View {
    @Binding var providerID: String
    @Binding var baseURL: String
    @Binding var apiKey: String
    @Binding var modelID: String
    @Binding var extraHeaders: [String: String]

    /// 是否显示模型选择（本地后端不需要）
    var showsModel: Bool = true
    /// 拉到模型列表后回调，方便外面持久化
    var onModelsFetched: (([String]) -> Void)? = nil

    @State private var models: [String] = []
    @State private var isFetching = false
    @State private var message: String?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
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

            fieldRow(loc("API 端点")) {
                TextField(loc("https://api.example.com/v1"), text: $baseURL)
                    .textFieldStyle(.roundedBorder)
                    .font(.callout.monospaced())
            }

            fieldRow(loc("API 密钥")) {
                SecureField(loc("粘贴服务商给你的密钥"), text: $apiKey)
                    .textFieldStyle(.roundedBorder)
            }

            if showsModel {
                fieldRow(loc("模型")) {
                    if models.isEmpty {
                        TextField(loc("模型 ID"), text: $modelID)
                            .textFieldStyle(.roundedBorder)
                            .font(.callout.monospaced())
                    } else {
                        Picker("", selection: $modelID) {
                            ForEach(models, id: \.self) { id in
                                Text(id).tag(id)
                            }
                            Divider()
                            Text(loc("自定义")).tag("")
                        }
                        .labelsHidden()
                        .pickerStyle(.menu)
                    }
                }
            }

            HStack(spacing: 10) {
                Button {
                    Task { await fetchModels() }
                } label: {
                    HStack(spacing: 6) {
                        if isFetching { ProgressView().controlSize(.small) }
                        Text(isFetching ? loc("正在连接…") : loc("测试连接并获取模型"))
                    }
                }
                .disabled(isFetching || baseURL.trimmingCharacters(in: .whitespaces).isEmpty)

                if let message {
                    Text(message)
                        .font(.caption2)
                        .foregroundStyle(failed ? .red : .secondary)
                        .lineLimit(3)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            if let preset = ProviderPresets.preset(for: providerID), let note = preset.note {
                Text(note)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func fieldRow<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        HStack(spacing: 8) {
            Text(title)
                .font(.caption)
                .foregroundStyle(.secondary)
                .frame(width: 64, alignment: .leading)
            content()
        }
    }

    private var providerBinding: Binding<String> {
        Binding(
            get: { providerID },
            set: { newValue in
                providerID = newValue
                guard let preset = ProviderPresets.preset(for: newValue) else { return }
                baseURL = preset.baseURL
                extraHeaders = ProviderPresets.requiredHeaders(forBaseURL: preset.baseURL)
                if modelID.trimmingCharacters(in: .whitespaces).isEmpty {
                    modelID = preset.modelHint
                }
            }
        )
    }

    private func fetchModels() async {
        guard let client = CoreManager.shared.makeClient() else {
            failed = true
            message = loc("Core 未运行，先启动 Core 再测试")
            return
        }
        isFetching = true
        failed = false
        message = nil
        defer { isFetching = false }
        do {
            let headers = extraHeaders.merging(
                ProviderPresets.requiredHeaders(forBaseURL: baseURL)
            ) { current, _ in current }
            let ids = try await client.fetchProviderModels(
                baseURL: baseURL,
                apiKey: apiKey,
                headers: headers
            )
            models = ids.sorted()
            failed = false
            message = loc("连接成功，可用模型 %d 个", ids.count)
            if !ids.contains(modelID), let first = models.first {
                modelID = first
            }
            onModelsFetched?(models)
        } catch {
            models = []
            failed = true
            message = error.localizedDescription
        }
    }
}
