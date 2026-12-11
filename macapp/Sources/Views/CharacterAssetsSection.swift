import SwiftUI
import UniformTypeIdentifiers
import SceneKit

/// A3.1 角色资源：3D 模型版本、声音、动作（US-A3.1-01 / AC-3）。
struct CharacterAssetsSection: View {
    let characterID: String

    @Environment(CoreManager.self) private var core
    @State private var models: [CharacterModelInfo] = []
    @State private var voices: [CharacterVoiceInfo] = []
    @State private var motions: [CharacterMotionInfo] = []
    @State private var errorText: String?
    @State private var isLoading = false
    @State private var importingModel = false
    @State private var importingVoice = false
    @State private var previewModel: CharacterModelInfo?
    @State private var pendingDeleteModel: CharacterModelInfo?
    @State private var pendingDeleteVoice: CharacterVoiceInfo?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label(loc("形象与声音"), systemImage: "cube.transparent")
                    .font(.headline)
                Spacer()
                if isLoading {
                    ProgressView().controlSize(.small)
                } else {
                    Button {
                        Task { await load() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .buttonStyle(.borderless)
                }
            }

            modelList
            voiceList
            if !motions.isEmpty {
                motionList
            }
            if let errorText {
                Text(errorText)
                    .font(.caption)
                    .foregroundStyle(.orange)
            }
        }
        .fileImporter(isPresented: $importingModel,
                      allowedContentTypes: modelTypes,
                      allowsMultipleSelection: false) { result in
            handleModelImport(result)
        }
        .fileImporter(isPresented: $importingVoice,
                      allowedContentTypes: voiceTypes,
                      allowsMultipleSelection: false) { result in
            handleVoiceImport(result)
        }
        .sheet(item: $previewModel) { model in
            ModelPreviewSheet(model: model)
        }
        .alert(loc("删除这个模型？"), isPresented: Binding(
            get: { pendingDeleteModel != nil },
            set: { if !$0 { pendingDeleteModel = nil } }
        ), presenting: pendingDeleteModel) { model in
            Button(loc("删除"), role: .destructive) {
                Task { await remove(model) }
                pendingDeleteModel = nil
            }
            Button(loc("取消"), role: .cancel) { pendingDeleteModel = nil }
        } message: { model in
            Text(model.displayName)
        }
        .alert(loc("删除这个声音样本？"), isPresented: Binding(
            get: { pendingDeleteVoice != nil },
            set: { if !$0 { pendingDeleteVoice = nil } }
        ), presenting: pendingDeleteVoice) { voice in
            Button(loc("删除"), role: .destructive) {
                Task { await remove(voice) }
                pendingDeleteVoice = nil
            }
            Button(loc("取消"), role: .cancel) { pendingDeleteVoice = nil }
        } message: { voice in
            Text(voice.displayName)
        }
        .task { await load() }
    }

    // MARK: 模型

    private var modelList: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(loc("3D 与立绘"))
                    .font(.subheadline.weight(.medium))
                Spacer()
                Button(loc("添加模型")) { importingModel = true }
                    .controlSize(.small)
            }
            if models.isEmpty {
                hint(loc("还没有绑定模型。VRM / GLB 需要先转成 USDZ 才能在应用内预览，立绘可直接看。"))
            } else {
                ForEach(models) { model in
                    HStack(spacing: 8) {
                        Button {
                            previewModel = model
                        } label: {
                            Text(model.kindLabel)
                                .font(.caption2.weight(.semibold))
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(.quaternary, in: Capsule())
                        }
                        .buttonStyle(.plain)

                        VStack(alignment: .leading, spacing: 1) {
                            Text(model.displayName).font(.callout)
                            if let path = model.filePath {
                                Text((path as NSString).lastPathComponent)
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        Spacer()
                        if model.isActiveModel {
                            Text(loc("使用中"))
                                .font(.caption2)
                                .foregroundStyle(.green)
                        } else {
                            Button(loc("启用")) {
                                Task { await activate(model) }
                            }
                            .controlSize(.small)
                        }
                        Button(role: .destructive) {
                            pendingDeleteModel = model
                        } label: {
                            Image(systemName: "trash")
                        }
                        .buttonStyle(.borderless)
                    }
                }
            }
        }
    }

    // MARK: 声音

    private var voiceList: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(loc("声音"))
                    .font(.subheadline.weight(.medium))
                Spacer()
                Button(loc("添加声音")) { importingVoice = true }
                    .controlSize(.small)
            }
            if voices.isEmpty {
                hint(loc("还没有声音样本"))
            } else {
                ForEach(voices) { voice in
                    HStack {
                        Text(voice.displayName).font(.callout)
                        if let engine = voice.engine {
                            Text(engine)
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        if voice.isDefaultVoice {
                            Text(loc("默认"))
                                .font(.caption2)
                                .foregroundStyle(.green)
                        }
                        Button(role: .destructive) {
                            pendingDeleteVoice = voice
                        } label: {
                            Image(systemName: "trash")
                        }
                        .buttonStyle(.borderless)
                    }
                }
            }
        }
    }

    private var motionList: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(loc("动作库"))
                .font(.subheadline.weight(.medium))
            Text(motions.map(\.displayName).joined(separator: "、"))
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    private func hint(_ text: String) -> some View {
        Text(text)
            .font(.caption)
            .foregroundStyle(.secondary)
    }

    // MARK: 数据

    private func client() -> APIClient? {
        core.makeClient()
    }

    private func load() async {
        guard let client = client() else { return }
        isLoading = true
        defer { isLoading = false }
        do {
            async let modelsTask = client.listCharacterModels(characterID: characterID)
            async let voicesTask = client.listCharacterVoices(characterID: characterID)
            async let motionsTask = client.listCharacterMotions(characterID: characterID)
            models = try await modelsTask
            voices = try await voicesTask
            motions = try await motionsTask
            errorText = nil
        } catch {
            errorText = loc("资源加载失败：%@", error.localizedDescription)
        }
    }

    private func activate(_ model: CharacterModelInfo) async {
        guard let client = client() else { return }
        do {
            _ = try await client.activateCharacterModel(characterID: characterID,
                                                        modelID: model.id)
            await load()
        } catch {
            errorText = loc("启用失败：%@", error.localizedDescription)
        }
    }

    private func remove(_ model: CharacterModelInfo) async {
        guard let client = client() else { return }
        do {
            try await client.deleteCharacterModel(characterID: characterID, modelID: model.id)
            await load()
        } catch {
            errorText = loc("删除失败：%@", error.localizedDescription)
        }
    }

    private func remove(_ voice: CharacterVoiceInfo) async {
        guard let client = client() else { return }
        do {
            try await client.deleteCharacterVoice(characterID: characterID, voiceID: voice.id)
            await load()
        } catch {
            errorText = loc("删除失败：%@", error.localizedDescription)
        }
    }

    private func handleModelImport(_ result: Result<[URL], Error>) {
        guard case .success(let urls) = result, let url = urls.first else { return }
        let ext = url.pathExtension.lowercased()
        let kind: String
        switch ext {
        case "vrm": kind = "vrm"
        case "glb", "gltf": kind = "glb"
        case "fbx": kind = "fbx"
        case "usdz", "scn", "png", "jpg", "jpeg", "heic": kind = "sprite"
        default: kind = "glb"
        }
        guard let client = client() else { return }
        Task {
            do {
                _ = try await client.createCharacterModel(
                    characterID: characterID,
                    name: url.deletingPathExtension().lastPathComponent,
                    kind: kind,
                    filePath: url.path,
                    isActive: models.isEmpty)
                await load()
            } catch {
                errorText = loc("添加模型失败：%@", error.localizedDescription)
            }
        }
    }

    private func handleVoiceImport(_ result: Result<[URL], Error>) {
        guard case .success(let urls) = result, let url = urls.first else { return }
        guard let client = client() else { return }
        Task {
            do {
                _ = try await client.createCharacterVoice(
                    characterID: characterID,
                    name: url.deletingPathExtension().lastPathComponent,
                    engine: "tts_engine_v1",
                    voiceRefPath: url.path,
                    isDefault: voices.isEmpty)
                await load()
            } catch {
                errorText = loc("添加声音失败：%@", error.localizedDescription)
            }
        }
    }

    private var modelTypes: [UTType] {
        var types: [UTType] = [.image, .data]
        if let usdz = UTType(filenameExtension: "usdz") { types.append(usdz) }
        if let vrm = UTType(filenameExtension: "vrm") { types.append(vrm) }
        if let glb = UTType(filenameExtension: "glb") { types.append(glb) }
        return types
    }

    private var voiceTypes: [UTType] {
        [.audio, .wav, .mp3]
    }
}

// MARK: - 预览

private struct ModelPreviewSheet: View {
    let model: CharacterModelInfo
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text(model.displayName).font(.headline)
                Spacer()
                Button(loc("关闭")) { dismiss() }
            }
            .padding()
            Divider()
            content
        }
        .frame(width: 520, height: 460)
    }

    @ViewBuilder
    private var content: some View {
        if let url = previewURL {
            ScenePreview(url: url)
        } else if let path = model.filePath, isImage(path) {
            AsyncImage(url: URL(fileURLWithPath: path)) { image in
                image.resizable().scaledToFit()
            } placeholder: {
                ProgressView()
            }
            .padding()
        } else {
            VStack(spacing: 8) {
                Image(systemName: "cube.transparent")
                    .font(.system(size: 36))
                    .foregroundStyle(.secondary)
                Text(loc("这个格式不能直接预览"))
                    .font(.callout)
                Text(loc("VRM / GLB 需要用外部工具转成 USDZ 后再导入，应用内只渲染 USDZ / SCN 与图片。"))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 24)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var previewURL: URL? {
        guard let path = model.filePath else { return nil }
        let ext = (path as NSString).pathExtension.lowercased()
        guard ["usdz", "scn", "dae"].contains(ext) else { return nil }
        let url = URL(fileURLWithPath: path)
        return FileManager.default.fileExists(atPath: url.path) ? url : nil
    }

    private func isImage(_ path: String) -> Bool {
        ["png", "jpg", "jpeg", "heic"].contains((path as NSString).pathExtension.lowercased())
    }
}

/// SceneKit 场景视图（加载 USDZ / SCN，缓慢自转）。
private struct ScenePreview: NSViewRepresentable {
    let url: URL

    func makeNSView(context: Context) -> SCNView {
        let view = SCNView()
        view.autoenablesDefaultLighting = true
        view.allowsCameraControl = true
        view.backgroundColor = .clear
        do {
            let scene = try SCNScene(url: url, options: nil)
            view.scene = scene
            let node = SCNNode()
            node.eulerAngles = SCNVector3(-0.1, 0.4, 0)
            node.addChildNode(scene.rootNode)
            scene.rootNode.eulerAngles.y = 0
            let rotate = SCNAction.repeatForever(
                SCNAction.rotateBy(x: 0, y: .pi * 2, z: 0, duration: 12))
            node.runAction(rotate)
            let wrapper = SCNScene()
            wrapper.rootNode.addChildNode(node)
            view.scene = wrapper
        } catch {
            view.backgroundColor = .black
        }
        return view
    }

    func updateNSView(_ nsView: SCNView, context: Context) {}
}
