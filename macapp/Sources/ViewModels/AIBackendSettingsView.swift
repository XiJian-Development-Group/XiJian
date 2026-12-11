import SwiftUI
import XiJianKit

/// AI 后端配置行
private struct BackendRow: View {
    let backend: AIBackend
    let isSelected: Bool
    let onSelect: () -> Void
    let onDelete: @MainActor () async -> Void
    let onEdit: () -> Void

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(backend.name)
                        .font(.headline)
                    if backend.isDefault {
                        Text(loc("默认"))
                            .font(.caption)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.accentColor.opacity(0.2))
                            .foregroundStyle(Color.accentColor)
                            .clipShape(Capsule())
                    }
                }
                Text("\(backend.type.capitalized) · \(backend.baseURL)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer()
            Menu {
                Button(loc("编辑"), systemImage: "pencil", action: onEdit)
                Divider()
                Button(role: .destructive) {
                    Task { await onDelete() }
                } label: {
                    Label(loc("删除"), systemImage: "trash")
                }
            } label: {
                Image(systemName: "ellipsis.circle")
                    .foregroundStyle(.secondary)
            }
            .menuStyle(.borderlessButton)
        }
        .padding(.vertical, 4)
        .contentShape(Rectangle())
        .onTapGesture(perform: onSelect)
        .background(isSelected ? Color.accentColor.opacity(0.1) : Color.clear)
    }
}

/// AI 后端设置页面
struct AIBackendSettingsView: View {
    @Environment(CoreManager.self) private var core
    @Environment(ThemeSettings.self) private var theme

    @State private var backends: [AIBackend] = []
    @State private var isLoading = false
    @State private var errorMessage: String?
    @State private var showError = false
    @State private var showAddSheet = false
    @State private var editingBackend: AIBackend?

    var body: some View {
        List {
            Section {
                ForEach(backends) { backend in
                    BackendRow(
                        backend: backend,
                        isSelected: editingBackend?.id == backend.id,
                        onSelect: { editingBackend = backend },
                        onDelete: { Task { await deleteBackend(backend) } },
                        onEdit: { editingBackend = backend }
                    )
                }
                if backends.isEmpty {
                    Text(loc("还没有配置 AI 后端。点右上角添加，选一个提供商，填密钥，测试连接后会列出可用模型。"))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, 12)
                }
            } header: {
                HStack {
                    Text(loc("AI 后端"))
                    Spacer()
                    Button {
                        showAddSheet = true
                    } label: {
                        Label(loc("添加后端"), systemImage: "plus.circle.fill")
                    }
                    .disabled(core.makeClient() == nil)
                }
            }

            if let editing = editingBackend {
                Section(loc("编辑后端：%@", editing.name)) {
                    BackendEditForm(backend: editing) { updated, modelID in
                        Task { await updateBackend(updated, modelID: modelID) }
                    } onCancel: {
                        editingBackend = nil
                    }
                }
            }
        }
        .navigationTitle(loc("AI 后端"))
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button {
                    showAddSheet = true
                } label: {
                    Label(loc("添加后端"), systemImage: "plus")
                }
                .disabled(core.makeClient() == nil)
            }
        }
        .sheet(isPresented: $showAddSheet) {
            NavigationStack {
                BackendEditForm(backend: nil) { new, modelID in
                    Task { await addBackend(new, modelID: modelID) }
                } onCancel: {
                    showAddSheet = false
                }
            }
        }
        .task { await loadBackends() }
        .alert(loc("错误"), isPresented: $showError, presenting: errorMessage) { _ in
            Button(loc("好")) {}
        } message: { msg in
            Text(msg)
        }
        .refreshable { await loadBackends() }
    }

    private func loadBackends() async {
        guard core.makeClient() != nil else { return }
        isLoading = true
        defer { isLoading = false }
        do {
            let client = try core.makeClientOrThrow()
            backends = try await client.listAIBackends()
        } catch {
            errorMessage = error.localizedDescription
            showError = true
        }
    }

    private func addBackend(_ backend: AIBackend, modelID: String) async {
        do {
            let client = try core.makeClientOrThrow()
            let created = try await client.createAIBackend(backend)
            backends.append(created)
            showAddSheet = false
            try await registerModelIfNeeded(modelID, backendID: created.id, client: client)
        } catch {
            errorMessage = error.localizedDescription
            showError = true
        }
    }

    private func updateBackend(_ backend: AIBackend, modelID: String) async {
        do {
            let client = try core.makeClientOrThrow()
            let updated = try await client.updateAIBackend(backend)
            if let idx = backends.firstIndex(where: { $0.id == backend.id }) {
                backends[idx] = updated
            }
            editingBackend = nil
            try await registerModelIfNeeded(modelID, backendID: updated.id, client: client)
        } catch {
            errorMessage = error.localizedDescription
            showError = true
        }
    }

    /// 把选中的模型登记进 Core，聊天页的模型选择器才看得到它。
    private func registerModelIfNeeded(_ modelID: String, backendID: String, client: APIClient) async throws {
        let trimmed = modelID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let models = try await client.listXijianModels()
        guard !models.contains(where: { $0.id == trimmed }) else { return }
        try await client.createXijianModel(name: trimmed, backendID: backendID)
    }

    private func deleteBackend(_ backend: AIBackend) async {
        do {
            let client = try core.makeClientOrThrow()
            try await client.deleteAIBackend(id: backend.id)
            backends.removeAll { $0.id == backend.id }
        } catch {
            errorMessage = error.localizedDescription
            showError = true
        }
    }
}

/// 后端编辑表单：与欢迎页共用同一块服务商配置（提供商、端点、密钥、模型列表）
private struct BackendEditForm: View {
    @Environment(\.dismiss) private var dismiss
    @State private var providerID = ProviderPresets.customID
    @State private var name = ""
    @State private var type = "openai_compatible"
    @State private var baseURL = ""
    @State private var apiKey = ""
    @State private var modelID = ""
    @State private var headers: [String: String] = [:]
    @State private var isDefault = false
    @State private var isSaving = false
    @State private var lastAutoName = ""

    let backend: AIBackend?
    let onSave: (AIBackend, String) -> Void
    let onCancel: () -> Void

    init(backend: AIBackend?, onSave: @escaping (AIBackend, String) -> Void, onCancel: @escaping () -> Void) {
        self.backend = backend
        self.onSave = onSave
        self.onCancel = onCancel

        if let backend {
            _name = State(initialValue: backend.name)
            _type = State(initialValue: backend.type)
            _baseURL = State(initialValue: backend.baseURL)
            _apiKey = State(initialValue: backend.apiKey)
            _headers = State(initialValue: backend.headers)
            _isDefault = State(initialValue: backend.isDefault)
            _providerID = State(initialValue: ProviderPresets.preset(forBaseURL: backend.baseURL)?.id ?? ProviderPresets.customID)
        }
    }

    var body: some View {
        Form {
            Section(loc("服务商")) {
                ProviderConfigFields(
                    providerID: $providerID,
                    baseURL: $baseURL,
                    apiKey: $apiKey,
                    modelID: $modelID,
                    extraHeaders: $headers
                )
            }

            Section(loc("名称")) {
                TextField(loc("给这个后端起个名字"), text: $name)
                    .textFieldStyle(.roundedBorder)
            }

            Section {
                Toggle(loc("设为默认后端"), isOn: $isDefault)
                Text(loc("保存后会把选中的模型登记进 Core，聊天页的模型选择器里就能看到它。"))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            Section {
                HStack {
                    Button(loc("取消")) { onCancel(); dismiss() }
                    Spacer()
                    Button(loc("保存")) { save() }
                        .disabled(isSaving || baseURL.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
        .padding()
        .frame(minWidth: 520, idealWidth: 620)
        .onChange(of: providerID) { _, newValue in
            guard let preset = ProviderPresets.preset(for: newValue) else { return }
            if name.trimmingCharacters(in: .whitespaces).isEmpty || name == lastAutoName {
                name = preset.name
                lastAutoName = preset.name
            }
        }
    }

    private func save() {
        isSaving = true
        let newBackend = AIBackend(
            id: backend?.id ?? "",
            name: name.trimmingCharacters(in: .whitespaces).isEmpty ? baseURL : name,
            type: type,
            baseURL: baseURL,
            apiKey: apiKey,
            headers: headers.merging(ProviderPresets.requiredHeaders(forBaseURL: baseURL)) { current, _ in current },
            isDefault: isDefault,
            createdAt: backend?.createdAt ?? Date(),
            updatedAt: Date()
        )
        onSave(newBackend, modelID)
        dismiss()
    }
}
