// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "FVideoApp",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .executable(name: "FVideoApp", targets: ["FVideoApp"])
    ],
    targets: [
        .executableTarget(
            name: "FVideoApp",
            path: "Sources/FVideoApp"
        ),
        .testTarget(name: "FVideoAppTests", dependencies: ["FVideoApp"])
    ]
)
