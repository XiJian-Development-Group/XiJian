import Foundation

// MARK: - A3.1 角色资源模型

/// 角色 3D 模型记录（`/v1/xijian/characters/<id>/models`）。
struct CharacterModelInfo: Decodable, Identifiable, Hashable {
    let id: String
    var name: String?
    var kind: String?
    var filePath: String?
    var version: Int?
    var isActive: Int?
    var texturePaths: [String]?
    var tags: [String]?

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case kind
        case format
        case filePath = "file_path"
        case modelURL = "model_url"
        case version
        case isActive = "is_active"
        case texturePaths = "texture_paths"
        case tags
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decodeIfPresent(String.self, forKey: .name)
        kind = try c.decodeIfPresent(String.self, forKey: .kind)
            ?? (try c.decodeIfPresent(String.self, forKey: .format))
        filePath = try c.decodeIfPresent(String.self, forKey: .filePath)
            ?? (try c.decodeIfPresent(String.self, forKey: .modelURL))
        version = try c.decodeIfPresent(Int.self, forKey: .version)
        isActive = try c.decodeIfPresent(Int.self, forKey: .isActive)
        texturePaths = try c.decodeIfPresent([String].self, forKey: .texturePaths)
        tags = try c.decodeIfPresent([String].self, forKey: .tags)
    }

    var isActiveModel: Bool { (isActive ?? 0) != 0 }
    var displayName: String { name ?? (filePath as NSString?)?.lastPathComponent ?? id }
    var kindLabel: String {
        switch (kind ?? "").lowercased() {
        case "vrm": return "VRM"
        case "glb": return "GLB"
        case "fbx": return "FBX"
        case "sprite": return "立绘"
        default: return kind ?? "—"
        }
    }
}

/// 角色声音记录。
struct CharacterVoiceInfo: Decodable, Identifiable, Hashable {
    let id: String
    var name: String?
    var engine: String?
    var isDefault: Int?
    var voiceRefPath: String?

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case engine
        case isDefault = "is_default"
        case voiceRefPath = "voice_ref_path"
        case profileRef = "profile_ref"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decodeIfPresent(String.self, forKey: .name)
        engine = try c.decodeIfPresent(String.self, forKey: .engine)
        isDefault = try c.decodeIfPresent(Int.self, forKey: .isDefault)
        voiceRefPath = try c.decodeIfPresent(String.self, forKey: .voiceRefPath)
            ?? (try c.decodeIfPresent(String.self, forKey: .profileRef))
    }

    var isDefaultVoice: Bool { (isDefault ?? 0) != 0 }
    var displayName: String { name ?? id }
}

/// 角色动作记录。
struct CharacterMotionInfo: Decodable, Identifiable, Hashable {
    let id: String
    var name: String?
    var animationRef: String?

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case animationRef = "animation_ref"
    }

    var displayName: String { name ?? id }
}

// MARK: - API

extension APIClient {

    func listCharacterModels(characterID: String) async throws -> [CharacterModelInfo] {
        let page: ListEnvelope<CharacterModelInfo> = try await get(
            "/v1/xijian/characters/\(characterID)/models")
        return page.data
    }

    func createCharacterModel(characterID: String, name: String, kind: String,
                              filePath: String, version: Int = 1,
                              isActive: Bool = false) async throws -> CharacterModelInfo {
        struct Body: Encodable {
            let name: String
            let kind: String
            let file_path: String
            let version: Int
            let is_active: Bool
        }
        return try await post(
            "/v1/xijian/characters/\(characterID)/models",
            body: Body(name: name, kind: kind, file_path: filePath,
                       version: version, is_active: isActive))
    }

    func activateCharacterModel(characterID: String, modelID: String) async throws -> CharacterModelInfo {
        try await post("/v1/xijian/characters/\(characterID)/models/\(modelID)/activate")
    }

    func deleteCharacterModel(characterID: String, modelID: String) async throws {
        struct Resp: Decodable { let deleted: Bool? }
        let _: Resp = try await delete("/v1/xijian/characters/\(characterID)/models/\(modelID)")
    }

    func listCharacterVoices(characterID: String) async throws -> [CharacterVoiceInfo] {
        let page: ListEnvelope<CharacterVoiceInfo> = try await get(
            "/v1/xijian/characters/\(characterID)/voices")
        return page.data
    }

    func createCharacterVoice(characterID: String, name: String, engine: String,
                              voiceRefPath: String, isDefault: Bool) async throws -> CharacterVoiceInfo {
        struct Body: Encodable {
            let name: String
            let engine: String
            let voice_ref_path: String
            let is_default: Bool
        }
        return try await post(
            "/v1/xijian/characters/\(characterID)/voices",
            body: Body(name: name, engine: engine,
                       voice_ref_path: voiceRefPath, is_default: isDefault))
    }

    func deleteCharacterVoice(characterID: String, voiceID: String) async throws {
        struct Resp: Decodable { let deleted: Bool? }
        let _: Resp = try await delete("/v1/xijian/characters/\(characterID)/voices/\(voiceID)")
    }

    func listCharacterMotions(characterID: String) async throws -> [CharacterMotionInfo] {
        let page: ListEnvelope<CharacterMotionInfo> = try await get(
            "/v1/xijian/characters/\(characterID)/motions")
        return page.data
    }
}
