// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "CrucibleScreen",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "ScreenCore", path: "Sources/ScreenCore"),
        .executableTarget(name: "crucible-screen", dependencies: ["ScreenCore"], path: "Sources/crucible-screen"),
        .testTarget(name: "ScreenCoreTests", dependencies: ["ScreenCore"], path: "Tests/ScreenCoreTests"),
    ]
)
