import Foundation
import Observation

/// 首页「固定角色」的唯一数据源。
///
/// 以前固定状态分别存在 HomeView 的 @State 和 PinnedCharacterCard 的 @AppStorage 里，
/// 卡片点「取消固定」只写了自己那份，首页那份没变，卡片就赖着不走。
@Observable
@MainActor
final class PinnedCharactersStore {
    static let shared = PinnedCharactersStore()

    private(set) var ids: Set<String>

    private init() {
        if let data = UserDefaults.standard.data(forKey: XJDefaultsKey.pinnedCharacters),
           let decoded = try? JSONDecoder().decode(Set<String>.self, from: data) {
            ids = decoded
        } else {
            ids = []
        }
    }

    func isPinned(_ id: String) -> Bool { ids.contains(id) }

    func toggle(_ id: String) {
        if ids.contains(id) {
            ids.remove(id)
        } else {
            ids.insert(id)
        }
        persist()
    }

    private func persist() {
        UserDefaults.standard.set(try? JSONEncoder().encode(ids), forKey: XJDefaultsKey.pinnedCharacters)
    }
}
