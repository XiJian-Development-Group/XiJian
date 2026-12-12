// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "XiJianInstaller",
    platforms: [.macOS(.v14)],
    targets: [
        .target(
            name: "InstallerCore",
            path: "Sources/InstallerCore"
        ),
        .executableTarget(
            name: "XiJianInstaller",
            dependencies: ["InstallerCore"],
            path: "Sources/XiJianInstaller"
        ),
        .executableTarget(
            name: "XiJianLauncher",
            path: "Sources/XiJianLauncher"
        ),
        .testTarget(
            name: "InstallerCoreTests",
            dependencies: ["InstallerCore"],
            path: "Tests/InstallerCoreTests"
        ),
    ]
)
