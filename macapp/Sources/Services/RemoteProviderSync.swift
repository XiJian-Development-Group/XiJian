import Foundation

// 远程 AI 的落地方式：Core 永远在本机跑，远程只是「推理交给服务商」。
//
// 以前选「远程 AI」会把 App 的 HTTP 客户端直接指向服务商地址
// （`useCustomServer = true`），于是角色、记忆、世界这些本地 API 全部被发到
// 服务商的域名下，对方只认自己的接口，回一串 401。这里的做法是反过来：
// 把服务商登记成 Core 里的一个 AI 后端，再登记一个同名模型，聊天请求照常
// 发给本机 Core，由 Core 把推理转发出去。

extension APIClient {

    /// 用「还没保存」的服务商配置拉模型列表。引导页与新建后端都走这条，
    /// 顺带充当连接测试：密钥不对时 Core 回一条能看懂的 502。
    func fetchProviderModels(baseURL: String,
                             apiKey: String,
                             headers: [String: String] = [:]) async throws -> [String] {
        struct Item: Codable { let id: String }
        struct Envelope: Codable { let data: [Item] }

        var body: [String: JSONValue] = ["base_url": .string(baseURL)]
        if !apiKey.isEmpty { body["api_key"] = .string(apiKey) }
        if !headers.isEmpty {
            body["headers"] = .object(headers.mapValues { .string($0) })
        }
        let envelope: Envelope = try await post("/v1/xijian/provider/models", body: body)
        return envelope.data.map(\.id)
    }

    /// 列出 Core 里登记的模型（含动态添加的远程模型）。
    func listXijianModels() async throws -> [ModelInfo] {
        let envelope: ListEnvelope<ModelInfo> = try await get("/v1/xijian/models")
        return envelope.data
    }

    /// 登记一个远程模型：name 就是发给服务商的模型 ID。
    @discardableResult
    func createXijianModel(name: String, backendID: String) async throws -> [String: JSONValue] {
        let body: [String: JSONValue] = [
            "name": .string(name),
            "backend_id": .string(backendID),
        ]
        return try await post("/v1/xijian/models", body: body)
    }

    func deleteXijianModel(name: String, modelID: String) async throws {
        try await deleteVoid("/v1/xijian/models/\(modelID)")
    }

    /// 问后端要它能提供的模型列表（Core 代理请求 `{base_url}/models`）。
    func remoteModelIDs(backendID: String) async throws -> [String] {
        struct Item: Codable { let id: String }
        struct Envelope: Codable { let data: [Item] }
        let envelope: Envelope = try await get("/v1/xijian/backends/\(backendID)/remote-models")
        return envelope.data.map(\.id)
    }
}

extension AIBackend {
    /// 复制一份并改几个字段：Core 的 patch 接受整份记录。
    func replacing(name: String? = nil,
                   baseURL: String? = nil,
                   apiKey: String? = nil,
                   headers: [String: String]? = nil,
                   isDefault: Bool? = nil) -> AIBackend {
        AIBackend(
            id: id,
            name: name ?? self.name,
            type: type,
            baseURL: baseURL ?? self.baseURL,
            apiKey: apiKey ?? self.apiKey,
            headers: headers ?? self.headers,
            isDefault: isDefault ?? self.isDefault,
            createdAt: createdAt,
            updatedAt: updatedAt
        )
    }
}

extension CoreManager {

    /// Core 里代表「用户在设置里填的那个远程服务商」的后端名。
    static let remoteBackendName = "XiJian Remote"

    /// 把设置页里的远程 AI 配置同步进 Core：一个后端 + 一个同名模型。
    /// 失败只记日志，不打断界面。
    func syncRemoteProvider(endpoint: String, apiKey: String, modelID: String) async {
        let trimmedEndpoint = endpoint.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedEndpoint.isEmpty else { return }
        guard let client = makeClient() else { return }

        let headers = ProviderPresets.requiredHeaders(forBaseURL: trimmedEndpoint)
        do {
            let backends = try await client.listAIBackends()
            let backendID: String
            if let existing = backends.first(where: { $0.name == Self.remoteBackendName }) {
                let updated = existing.replacing(
                    baseURL: trimmedEndpoint,
                    apiKey: apiKey,
                    headers: headers,
                    isDefault: true
                )
                let saved = try await client.updateAIBackend(updated)
                backendID = saved.id
            } else {
                let created = try await client.createAIBackend(
                    AIBackend(
                        id: UUID().uuidString.lowercased(),
                        name: Self.remoteBackendName,
                        type: "openai_compatible",
                        baseURL: trimmedEndpoint,
                        apiKey: apiKey,
                        headers: headers,
                        isDefault: true,
                        createdAt: Date(),
                        updatedAt: Date()
                    )
                )
                backendID = created.id
            }

            let trimmedModel = modelID.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmedModel.isEmpty else { return }
            let models = try await client.listXijianModels()
            if !models.contains(where: { $0.id == trimmedModel }) {
                try await client.createXijianModel(name: trimmedModel, backendID: backendID)
            }
            appendLog(loc("[XiJian] 远程 AI 已接入 Core：%@ · %@", trimmedEndpoint, trimmedModel))
        } catch {
            appendLog(loc("[XiJian] 同步远程 AI 配置失败：%@", error.localizedDescription))
        }
    }

    /// 拉取服务商可用模型列表（先保证后端已登记）。
    func fetchRemoteModelIDs(endpoint: String, apiKey: String) async -> Result<[String], Error> {
        guard let client = makeClient() else {
            return .failure(APIError.coreNotRunning)
        }
        do {
            let backends = try await client.listAIBackends()
            let headers = ProviderPresets.requiredHeaders(forBaseURL: endpoint)
            let backendID: String
            if let existing = backends.first(where: { $0.name == Self.remoteBackendName }) {
                let saved = try await client.updateAIBackend(
                    existing.replacing(baseURL: endpoint, apiKey: apiKey, headers: headers)
                )
                backendID = saved.id
            } else {
                let created = try await client.createAIBackend(
                    AIBackend(
                        id: UUID().uuidString.lowercased(),
                        name: Self.remoteBackendName,
                        type: "openai_compatible",
                        baseURL: endpoint,
                        apiKey: apiKey,
                        headers: headers,
                        isDefault: true,
                        createdAt: Date(),
                        updatedAt: Date()
                    )
                )
                backendID = created.id
            }
            let ids = try await client.remoteModelIDs(backendID: backendID)
            return .success(ids)
        } catch {
            return .failure(error)
        }
    }
}
