import Foundation
import InstallerCore

func cliUsage() {
    print("""
    隙间安装器
      XiJianInstaller install    [--payload <目录>] [--root <目录>] [--no-launchctl]
      XiJianInstaller uninstall  [--root <目录>]
      XiJianInstaller status     [--root <目录>] [--json]
    """)
}

func runCLI() -> Never {
    var arguments = Array(CommandLine.arguments.dropFirst())
    guard let command = arguments.first else {
        cliUsage()
        exit(2)
    }
    arguments.removeFirst()

    func value(_ name: String) -> String? {
        guard let index = arguments.firstIndex(of: name), index + 1 < arguments.count else { return nil }
        return arguments[index + 1]
    }

    let root = value("--root").map { URL(fileURLWithPath: $0) }
    let paths = InstallPaths(root: root)
    let noLaunchctl = arguments.contains("--no-launchctl")

    let payloadURL: URL = {
        if let explicit = value("--payload") { return URL(fileURLWithPath: explicit) }
        if let resource = Bundle.main.resourceURL?.appendingPathComponent("Payload") { return resource }
        return URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent("Payload")
    }()

    let installer = Installer(
        paths: paths,
        payload: payloadURL,
        useLaunchctl: !noLaunchctl && root == nil,
        log: { print($0) }
    )

    switch command {
    case "install":
        do {
            try installer.installWithRetry()
            print("安装位置：\(paths.support.path)")
        } catch {
            FileHandle.standardError.write(Data("安装失败：\(error.localizedDescription)\n".utf8))
            exit(1)
        }

    case "uninstall":
        do {
            try installer.uninstall()
        } catch {
            FileHandle.standardError.write(Data("卸载失败：\(error.localizedDescription)\n".utf8))
            exit(1)
        }

    case "status":
        let status = installer.status()
        if arguments.contains("--json") {
            let payload: [String: Any] = [
                "installed": status.installed,
                "coreRunning": status.coreRunning,
                "corePort": status.corePort ?? 0,
                "agentRunning": status.agentRunning,
                "coreVersion": status.coreVersion ?? "",
                "payloadVersion": status.payloadVersion ?? "",
                "dataPath": status.dataPath,
            ]
            let data = (try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])) ?? Data()
            print(String(data: data, encoding: .utf8) ?? "{}")
        } else {
            print("已安装：\(status.installed ? "是" : "否")")
            print("Core：\(status.coreRunning ? "运行中" : "未运行")\(status.corePort.map { "，端口 \($0)" } ?? "")")
            print("Agent：\(status.agentRunning ? "运行中" : "未运行")")
            print("版本：\(status.coreVersion ?? "未知")")
            print("数据：\(status.dataPath)")
        }

    default:
        cliUsage()
        exit(2)
    }
    exit(0)
}
