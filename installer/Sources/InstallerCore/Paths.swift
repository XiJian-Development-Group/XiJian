import Foundation

/// 安装位置。`root` 为空时使用当前用户的家目录；测试时传临时目录，
/// 所有写入都落在它下面，不会碰到真实系统。
public struct InstallPaths {
    public let root: URL

    public init(root: URL? = nil) {
        self.root = root ?? FileManager.default.homeDirectoryForCurrentUser
    }

    public var support: URL {
        root.appendingPathComponent("Library/Application Support/XiJian", isDirectory: true)
    }

    public var core: URL {
        support.appendingPathComponent("Core", isDirectory: true)
    }

    public var tmp: URL {
        support.appendingPathComponent("tmp", isDirectory: true)
    }

    public var logs: URL {
        root.appendingPathComponent("Library/Logs/XiJian", isDirectory: true)
    }

    public var launchAgents: URL {
        root.appendingPathComponent("Library/LaunchAgents", isDirectory: true)
    }

    public var applications: URL {
        root.appendingPathComponent("Applications", isDirectory: true)
    }

    public var binDirectory: URL {
        root.appendingPathComponent("usr/local/bin", isDirectory: true)
    }

    public var coreBinary: URL { core.appendingPathComponent("xijian-api") }
    public var coreInternal: URL { core.appendingPathComponent("_internal", isDirectory: true) }
    public var coreWebUI: URL { core.appendingPathComponent("webui", isDirectory: true) }
    /// Agent 跟着 Core 放在同一个目录，不往「应用程序」里塞。
    public var agentApp: URL { core.appendingPathComponent("Agent.app", isDirectory: true) }

    /// 旧版本把 Agent 装在 ~/Applications，升级时清掉。
    public var legacyAgentApp: URL { applications.appendingPathComponent("隙间 Agent.app", isDirectory: true) }
    public var launcherApp: URL { applications.appendingPathComponent("隙间.app", isDirectory: true) }
    public var cliShim: URL { binDirectory.appendingPathComponent("xijian") }

    public var corePlist: URL { launchAgents.appendingPathComponent("com.skyc8266.xijian.core.plist") }
    public var agentPlist: URL { launchAgents.appendingPathComponent("com.skyc8266.xijian.agent.plist") }

    public var coreDiscovery: URL { tmp.appendingPathComponent("xijian_core.json") }
    public var agentDiscovery: URL { tmp.appendingPathComponent("xijian_agent.json") }
    public var tokenFile: URL { tmp.appendingPathComponent("xijian.token") }

    public var backups: URL { core.appendingPathComponent(".backups", isDirectory: true) }

    /// 用户数据：这些在覆盖更新时必须保留。
    public var preservedNames: [String] {
        ["config.toml", "models", "files", "snapshots", "audit", "logs", "xijian.db"]
    }

    /// 程序文件：这些在覆盖更新时替换，旧版本先备份。
    public var programNames: [String] {
        ["xijian-api", "_internal", "webui", "VERSION"]
    }

    /// 备份时多算一个 Agent；它由 copyApps 单独搬运，不在 programNames 里。
    public var backupNames: [String] {
        programNames + ["Agent.app"]
    }
}
