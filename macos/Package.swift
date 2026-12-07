// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "PitwallIsland",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "PitwallIsland"),
        .testTarget(name: "PitwallIslandTests", dependencies: ["PitwallIsland"]),
    ]
)
