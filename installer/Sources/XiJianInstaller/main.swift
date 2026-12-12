import AppKit
import Foundation

// 有参数走命令行（供脚本与自动更新使用），没有参数打开窗口。
if CommandLine.arguments.count > 1 {
    runCLI()
} else {
    let application = NSApplication.shared
    let controller = InstallerWindowController()
    application.delegate = controller
    application.setActivationPolicy(.regular)
    application.run()
}
