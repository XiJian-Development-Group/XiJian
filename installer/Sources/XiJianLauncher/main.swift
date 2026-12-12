import AppKit
import Foundation

/// 隙间快捷入口：读 Core 的 discovery，把 WebUI 交给默认浏览器。
/// `--print` 只输出地址（供测试与脚本使用），不打开浏览器。

let support = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Application Support/XiJian", isDirectory: true)
let discovery = support.appendingPathComponent("tmp/xijian_core.json")

func coreURL() -> URL? {
    guard
        let data = try? Data(contentsOf: discovery),
        let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
        let port = object["port"] as? Int,
        let pid = object["pid"] as? Int,
        kill(Int32(pid), 0) == 0
    else { return nil }
    return URL(string: "http://127.0.0.1:\(port)/")
}

if CommandLine.arguments.contains("--print") {
    if let url = coreURL() {
        print(url.absoluteString)
        exit(0)
    }
    print("not-running")
    exit(1)
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)

if let url = coreURL() {
    NSWorkspace.shared.open(url)
    exit(0)
}

let alert = NSAlert()
alert.messageText = "隙间没有在运行"
alert.informativeText = "先启动隙间（打开菜单栏的隙间 Agent，或用 xijian start），再点这个图标。"
alert.alertStyle = .informational
alert.addButton(withTitle: "好")
alert.runModal()
exit(1)
