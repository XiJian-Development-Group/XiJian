import SwiftUI
import XiJianKit

// MARK: - 桌宠视图模型

/// 桌宠窗口内的可视状态（窗口与中枢共享同一实例）。
@MainActor
final class DesktopPetViewModel: ObservableObject {
    @Published var name: String
    @Published var colorSeed: String
    @Published var canFly: Bool
    @Published var canInteract: Bool
    @Published var isWalking = false
    /// 每次 +1 触发一次挥手动画
    @Published private(set) var waveCount = 0

    init(name: String, colorSeed: String, canFly: Bool, canInteract: Bool) {
        self.name = name
        self.colorSeed = colorSeed
        self.canFly = canFly
        self.canInteract = canInteract
    }

    func playWave() {
        waveCount += 1
    }

    /// 由 id 派生一个稳定色相，保证同一角色每次颜色一致
    var hue: Double {
        let hash = colorSeed.unicodeScalars.reduce(0) { acc, scalar in
            (acc &* 31 &+ Int(scalar.value)) % 360
        }
        return Double(hash) / 360.0
    }
}

/// 动态壁纸的视图状态。
@MainActor
final class DesktopWallpaperViewModel: ObservableObject {
    @Published var name: String
    @Published var colorSeed: String

    init(name: String, colorSeed: String) {
        self.name = name
        self.colorSeed = colorSeed
    }

    var hue: Double {
        let hash = colorSeed.unicodeScalars.reduce(0) { acc, scalar in
            (acc &* 31 &+ Int(scalar.value)) % 360
        }
        return Double(hash) / 360.0
    }
}

// MARK: - 桌宠本体

/// 桌宠形象：程序化绘制的圆滚滚角色，不依赖外部素材。
struct DesktopPetBodyView: View {
    @ObservedObject var viewModel: DesktopPetViewModel

    var body: some View {
        VStack(spacing: 4) {
            ZStack {
                Ellipse()
                    .fill(
                        LinearGradient(
                            colors: [
                                Color(hue: viewModel.hue, saturation: 0.55, brightness: 0.95),
                                Color(hue: viewModel.hue, saturation: 0.65, brightness: 0.78)
                            ],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                    .frame(width: 68, height: 62)
                    .shadow(color: .black.opacity(0.18), radius: 6, y: 3)

                // 眼睛
                HStack(spacing: 14) {
                    Circle().fill(Color.white.opacity(0.95)).frame(width: 11, height: 13)
                    Circle().fill(Color.white.opacity(0.95)).frame(width: 11, height: 13)
                }
                .offset(y: -6)

                // 腮红
                HStack(spacing: 26) {
                    Circle().fill(Color.pink.opacity(0.45)).frame(width: 9, height: 6)
                    Circle().fill(Color.pink.opacity(0.45)).frame(width: 9, height: 6)
                }
                .offset(y: 8)

                // 挥手的小手
                if viewModel.waveCount > 0 {
                    Circle()
                        .fill(Color(hue: viewModel.hue, saturation: 0.6, brightness: 0.85))
                        .frame(width: 14, height: 14)
                        .offset(x: 34, y: -10)
                        .transition(.scale)
                }
            }
            .offset(y: viewModel.canFly ? -6 : 0)

            Text(viewModel.name)
                .font(.caption2.weight(.medium))
                .foregroundStyle(.secondary)
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(.regularMaterial, in: Capsule())
        }
        .frame(width: 120, height: 120)
        .animation(.easeInOut(duration: 0.4), value: viewModel.waveCount)
        .animation(.easeInOut(duration: 0.6), value: viewModel.canFly)
    }
}

// MARK: - 动态壁纸

/// 动态壁纸内容：按时间变化的场景，角色在场景里走动。
/// 一秒一帧的节流，保证 CPU 占用低（AC-3）。
struct DesktopWallpaperView: View {
    @ObservedObject var viewModel: DesktopWallpaperViewModel

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            let hour = Calendar.current.component(.hour, from: context.date)
            ZStack {
                LinearGradient(
                    colors: skyColors(hour: hour),
                    startPoint: .top,
                    endPoint: .bottom
                )
                sunOrMoon(hour: hour)
                hills
                walker
            }
        }
        .ignoresSafeArea()
    }

    private func skyColors(hour: Int) -> [Color] {
        switch hour {
        case 5..<8:
            return [Color(red: 0.99, green: 0.76, blue: 0.55), Color(red: 0.55, green: 0.62, blue: 0.85)]
        case 8..<17:
            return [Color(red: 0.53, green: 0.78, blue: 0.94), Color(red: 0.85, green: 0.92, blue: 0.98)]
        case 17..<20:
            return [Color(red: 0.98, green: 0.62, blue: 0.44), Color(red: 0.45, green: 0.40, blue: 0.66)]
        default:
            return [Color(red: 0.12, green: 0.14, blue: 0.28), Color(red: 0.05, green: 0.06, blue: 0.14)]
        }
    }

    @ViewBuilder
    private func sunOrMoon(hour: Int) -> some View {
        if (6..<18).contains(hour) {
            Circle()
                .fill(Color.yellow.opacity(0.85))
                .frame(width: 90, height: 90)
                .blur(radius: 8)
                .offset(x: 240, y: -260)
        } else {
            Circle()
                .fill(Color.white.opacity(0.8))
                .frame(width: 60, height: 60)
                .offset(x: 260, y: -280)
        }
    }

    private var hills: some View {
        VStack {
            Spacer()
            ZStack(alignment: .bottom) {
                Ellipse()
                    .fill(Color.black.opacity(0.22))
                    .frame(width: 900, height: 260)
                    .offset(x: -220)
                Ellipse()
                    .fill(Color.black.opacity(0.30))
                    .frame(width: 760, height: 220)
                    .offset(x: 260)
            }
        }
    }

    private var walker: some View {
        HStack {
            Spacer()
            ZStack {
                Ellipse()
                    .fill(Color(hue: viewModel.hue, saturation: 0.5, brightness: 0.95).opacity(0.9))
                    .frame(width: 46, height: 52)
                HStack(spacing: 9) {
                    Circle().fill(Color.white.opacity(0.9)).frame(width: 8, height: 9)
                    Circle().fill(Color.white.opacity(0.9)).frame(width: 8, height: 9)
                }
                .offset(y: -4)
            }
            .padding(.trailing, 220)
            .padding(.bottom, 90)
        }
    }
}
