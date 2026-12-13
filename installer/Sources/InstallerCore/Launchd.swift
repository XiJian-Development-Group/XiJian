import Foundation

/// launchd 配置的生成与启停。
public enum Launchd {
    public static let coreLabel = "com.skyc8266.xijian.core"
    public static let agentLabel = "com.skyc8266.xijian.agent"

    static func escape(_ value: String) -> String {
        value
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
    }

    public static func corePlist(paths: InstallPaths) -> String {
        """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
            <key>Label</key>
            <string>\(coreLabel)</string>
            <key>ProgramArguments</key>
            <array><string>\(escape(paths.coreBinary.path))</string></array>
            <key>WorkingDirectory</key>
            <string>\(escape(paths.core.path))</string>
            <key>RunAtLoad</key><true/>
            <key>KeepAlive</key>
            <dict><key>SuccessfulExit</key><false/></dict>
            <key>ThrottleInterval</key><integer>10</integer>
            <key>LimitLoadToSessionType</key><string>Aqua</string>
            <key>StandardOutPath</key>
            <string>\(escape(paths.logs.appendingPathComponent("core.log").path))</string>
            <key>StandardErrorPath</key>
            <string>\(escape(paths.logs.appendingPathComponent("core.log").path))</string>
        </dict>
        </plist>
        """
    }

    public static func agentPlist(paths: InstallPaths) -> String {
        let binary = paths.agentApp.appendingPathComponent("Contents/MacOS/XiJianAgent").path
        return """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
            <key>Label</key>
            <string>\(agentLabel)</string>
            <key>ProgramArguments</key>
            <array><string>\(escape(binary))</string></array>
            <key>RunAtLoad</key><true/>
            <key>KeepAlive</key>
            <dict><key>SuccessfulExit</key><false/></dict>
            <key>ThrottleInterval</key><integer>10</integer>
            <key>LimitLoadToSessionType</key><string>Aqua</string>
            <key>StandardOutPath</key>
            <string>\(escape(paths.logs.appendingPathComponent("agent.log").path))</string>
            <key>StandardErrorPath</key>
            <string>\(escape(paths.logs.appendingPathComponent("agent.log").path))</string>
        </dict>
        </plist>
        """
    }

    @discardableResult
    public static func bootstrap(plist: URL, useLaunchctl: Bool) -> Bool {
        guard useLaunchctl else { return false }
        let domain = "gui/\(getuid())"
        let label = label(of: plist)
        // 已加载时先摘掉，再加载新内容。bootout 是异步的，
        // 紧跟其后的 bootstrap 偶尔会撞上「service already loaded」；
        // 失败后等一拍重试一次，避免第一次安装被误判成失败。
        _ = Shell.run("/bin/launchctl", ["bootout", "\(domain)/\(label)"])
        Thread.sleep(forTimeInterval: 0.4)
        var result = Shell.run("/bin/launchctl", ["bootstrap", domain, plist.path])
        if result.status != 0 {
            Thread.sleep(forTimeInterval: 1.0)
            _ = Shell.run("/bin/launchctl", ["bootout", "\(domain)/\(label)"])
            Thread.sleep(forTimeInterval: 0.4)
            result = Shell.run("/bin/launchctl", ["bootstrap", domain, plist.path])
        }
        return result.status == 0
    }

    @discardableResult
    public static func bootout(label: String, useLaunchctl: Bool) -> Bool {
        guard useLaunchctl else { return false }
        let domain = "gui/\(getuid())"
        return Shell.run("/bin/launchctl", ["bootout", "\(domain)/\(label)"]).status == 0
    }

    static func label(of plist: URL) -> String {
        plist.deletingPathExtension().lastPathComponent
    }
}
