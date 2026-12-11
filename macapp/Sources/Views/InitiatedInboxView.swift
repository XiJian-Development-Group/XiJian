import SwiftUI
import XiJianKit

/// 收件箱：角色主动发起的消息与通话（规格 §A7）。
///
/// 数据来自 `InitiatedActionCenter`（WS 推送 + 启动时拉取），
/// 一切操作都回写服务端 `POST /v1/xijian/initiated-actions/<id>/respond`。
struct InitiatedInboxView: View {
    @Environment(CoreManager.self) private var core
    @ObservedObject private var center = InitiatedActionCenter.shared
    @State private var isRefreshing = false
    @State private var respondingIDs: Set<String> = []
    @State private var appVM = AppViewModel.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider()
            content
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(BackgroundLayerView().opacity(0.2))
        .task {
            center.markAllRead()
            if center.inbox.isEmpty {
                await refresh()
            }
        }
    }

    // MARK: 头部

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: XJSpacing.md) {
            VStack(alignment: .leading, spacing: 2) {
                Text(loc("收件箱"))
                    .font(.title2.bold())
                Text(loc("角色主动发来的消息与通话"))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Toggle(loc("通知"), isOn: Binding(
                get: { center.notificationsEnabled },
                set: { newValue in Task { await center.setNotificationsEnabled(newValue) } }
            ))
            .toggleStyle(.switch)
            .controlSize(.small)
            Button {
                Task { await refresh() }
            } label: {
                if isRefreshing {
                    ProgressView().controlSize(.small)
                } else {
                    Image(systemName: "arrow.clockwise")
                }
            }
            .buttonStyle(.borderless)
            .help(loc("刷新"))
            .disabled(isRefreshing)
        }
        .padding(XJSpacing.lg)
    }

    // MARK: 列表

    @ViewBuilder
    private var content: some View {
        if let error = center.lastError {
            errorBanner(error)
        }
        if center.inbox.isEmpty {
            emptyState
        } else {
            ScrollView {
                LazyVStack(spacing: XJSpacing.sm) {
                    ForEach(center.inbox) { action in
                        row(action)
                    }
                }
                .padding(XJSpacing.lg)
            }
        }
    }

    private func errorBanner(_ text: String) -> some View {
        HStack(spacing: XJSpacing.sm) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange)
            Text(text)
                .font(.callout)
            Spacer()
        }
        .padding(.horizontal, XJSpacing.lg)
        .padding(.vertical, XJSpacing.sm)
        .background(.orange.opacity(0.08))
    }

    private var emptyState: some View {
        VStack(spacing: XJSpacing.md) {
            Image(systemName: "tray")
                .font(.system(size: 40))
                .foregroundStyle(.secondary)
            Text(loc("还没有主动消息"))
                .font(.headline)
            Text(loc("角色想找你说话或来电时会出现在这里，也会弹系统通知"))
                .font(.caption)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(XJSpacing.xl)
    }

    // MARK: 行

    private func row(_ action: InitiatedAction) -> some View {
        HStack(alignment: .top, spacing: XJSpacing.md) {
            avatar(for: action)
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(action.displayName)
                        .font(.headline)
                    Label(action.kindValue.label, systemImage: action.kindValue.icon)
                        .font(.caption2)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(.quaternary, in: Capsule())
                    Spacer()
                    Text(relativeTime(action.triggeredDate))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
                Text(action.previewText)
                    .font(.callout)
                    .foregroundStyle(.primary)
                    .lineLimit(3)
                HStack(spacing: XJSpacing.sm) {
                    Text(action.statusLabel)
                        .font(.caption2)
                        .foregroundStyle(action.isPending ? Color.accentColor : .secondary)
                    Spacer()
                    if action.isPending {
                        if respondingIDs.contains(action.id) {
                            ProgressView().controlSize(.small)
                        } else {
                            Button(loc("接受")) {
                                respond(action, with: .accepted)
                            }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)
                            Button(loc("拒绝")) {
                                respond(action, with: .declined)
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                        }
                    } else if action.statusValue == .accepted {
                        Button(loc("去对话")) {
                            appVM.selectedCharacterID = action.characterID
                            appVM.selectedTab = .chat
                        }
                        .buttonStyle(.link)
                        .controlSize(.small)
                    }
                }
                .padding(.top, 2)
            }
        }
        .padding(XJSpacing.md)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: XJRadius.card, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: XJRadius.card, style: .continuous)
                .strokeBorder(.quaternary, lineWidth: 0.5)
        )
    }

    private func respond(_ action: InitiatedAction, with response: InitiatedAction.Response) {
        respondingIDs.insert(action.id)
        Task {
            await center.respond(action, with: response)
            respondingIDs.remove(action.id)
        }
    }

    private func avatar(for action: InitiatedAction) -> some View {
        let initial = String(action.displayName.prefix(1))
        return Text(initial)
            .font(.system(size: 18, weight: .semibold, design: .rounded))
            .frame(width: 40, height: 40)
            .background(action.isPending ? Color.accentColor.opacity(0.15) : Color.secondary.opacity(0.12),
                        in: Circle())
    }

    // MARK: 工具

    private func relativeTime(_ date: Date?) -> String {
        guard let date else { return "" }
        let formatter = RelativeDateTimeFormatter()
        formatter.locale = Locale(identifier: loc("zh-Hans") == "zh-Hans" ? "zh_Hans" : Locale.current.identifier)
        return formatter.localizedString(for: date, relativeTo: Date())
    }

    private func refresh() async {
        guard !isRefreshing else { return }
        isRefreshing = true
        if !center.isListening, let info = core.connectionInfo {
            center.attach(baseURL: info.baseURL, token: info.token)
        }
        await center.refresh()
        isRefreshing = false
    }
}
