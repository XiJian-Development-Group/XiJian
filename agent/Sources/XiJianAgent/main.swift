import AppKit
import Foundation

/// 入口：解析参数、加载 token、启动 HTTP、可选地挂菜单栏。
///
/// `--headless` 用于自动化验证：不创建状态栏图标，也能跑同一套 HTTP 接口。

/// 进程内全局：信号源需要持有，否则回调立刻失效。
struct Options {
    var headless = false
    var verbose = false
    var port: UInt16 = 18501
    var tokenFile: URL = Paths.defaultTokenFile
}

func parseOptions(_ arguments: [String]) -> Options {
    var options = Options()
    var index = 0
    while index < arguments.count {
        switch arguments[index] {
        case "--headless":
            options.headless = true
        case "--verbose":
            options.verbose = true
        case "--port":
            if index + 1 < arguments.count, let value = UInt16(arguments[index + 1]) {
                options.port = value
                index += 1
            }
        case "--token-file":
            if index + 1 < arguments.count {
                options.tokenFile = URL(fileURLWithPath: arguments[index + 1])
                index += 1
            }
        default:
            break
        }
        index += 1
    }
    if let envToken = ProcessInfo.processInfo.environment["XIJIAN_TOKEN_FILE"], !envToken.isEmpty {
        options.tokenFile = URL(fileURLWithPath: envToken)
    }
    return options
}

func loadToken(from url: URL) throws -> String {
    guard let raw = try? String(contentsOf: url, encoding: .utf8) else {
        throw AgentError.tokenMissing(url.path)
    }
    let token = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    if token.isEmpty {
        throw AgentError.tokenMissing(url.path)
    }
    return token
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var menuBar: MenuBarController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        menuBar = MenuBarController(
            openUI: {},
            quit: {
                Paths.removeDiscovery()
                NSApp.terminate(nil)
            }
        )
    }

    func applicationWillTerminate(_ notification: Notification) {
        Paths.removeDiscovery()
    }
}

let options = parseOptions(Array(CommandLine.arguments.dropFirst()))

func logStage(_ message: String) {
    if options.verbose {
        FileHandle.standardError.write(Data("xijian-agent[stage]: \(message)\n".utf8))
    }
}

logStage("start")
let token: String
do {
    token = try loadToken(from: options.tokenFile)
    logStage("token loaded")
} catch {
    FileHandle.standardError.write(Data("xijian-agent: \(error.localizedDescription)\n".utf8))
    exit(2)
}

DesktopController.shared.headless = options.headless
let service = AgentService(token: token)
let server = HTTPServer { request in
    service.handle(request)
}
logStage("server created")

do {
    let port = try server.start(preferredPort: options.port)
    logStage("listening on \(port)")
    Paths.writeDiscovery(port: port)
    logStage("discovery written")
    if !options.headless {
        print("xijian-agent listening on 127.0.0.1:\(port)")
    }

    // C 级信号处理只做两件事：删 discovery、退出。
    // DispatchSourceSignal 在这台机器上创建即崩，改用 signal() 回调。
    signal(SIGTERM) { _ in
        Paths.removeDiscovery()
        exit(0)
    }
    signal(SIGINT) { _ in
        Paths.removeDiscovery()
        exit(0)
    }
} catch {
    FileHandle.standardError.write(Data("xijian-agent: \(error.localizedDescription)\n".utf8))
    exit(1)
}

logStage("entering run loop")
if options.headless {
    RunLoop.main.run()
} else {
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate
    app.run()
}

var signalSources: [DispatchSourceSignal] = []
