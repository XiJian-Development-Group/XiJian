// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "XiJianAgent",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "XiJianAgent",
            path: "Sources/XiJianAgent"
        ),
        .testTarget(
            name: "XiJianAgentTests",
            dependencies: ["XiJianAgent"],
            path: "Tests/XiJianAgentTests"
        ),
    ]
)
