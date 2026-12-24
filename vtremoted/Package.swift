// swift-tools-version:5.9
import PackageDescription
import Foundation

// Some Swift drivers record the deployment target as the SDK version.
// That enables legacy colour management and clips HLG highlights.
func daemonLinkerSettings() throws -> [LinkerSetting] {
    #if os(macOS)
    let query = Process()
    let output = Pipe()
    query.executableURL = URL(fileURLWithPath: "/usr/bin/xcrun")
    query.arguments = ["--sdk", "macosx", "--show-sdk-version"]
    query.standardOutput = output
    try query.run()
    query.waitUntilExit()
    let sdk = String(decoding: output.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        .trimmingCharacters(in: .whitespacesAndNewlines)
    guard query.terminationStatus == 0, !sdk.isEmpty else {
        fatalError("Cannot determine the macOS SDK version for vtremoted")
    }
    let minimum = ProcessInfo.processInfo.environment["MACOSX_DEPLOYMENT_TARGET"] ?? "13.0"
    return [.unsafeFlags(["-Xlinker", "-platform_version", "-Xlinker", "macos",
                          "-Xlinker", minimum, "-Xlinker", sdk])]
    #else
    return []
    #endif
}

let package = Package(
    name: "vtremoted",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .library(name: "VTRemotedCore", targets: ["VTRemotedCore"]),
        .executable(name: "vtremoted", targets: ["vtremoted"])
    ],
    targets: [
        .target(
            name: "VTRemotedCore",
            dependencies: [],
            path: "Sources/VTRemotedCore",
            swiftSettings: [
                .define("VTR_SWIFT_PACKAGE")
            ]
        ),
        .executableTarget(
            name: "vtremoted",
            dependencies: ["VTRemotedCore"],
            path: "Sources/vtremoted",
            swiftSettings: [
                .define("VTR_SWIFT_PACKAGE")
            ],
            linkerSettings: try daemonLinkerSettings()
        ),
        .testTarget(
            name: "VTRemotedCoreTests",
            dependencies: ["VTRemotedCore"],
            path: "Tests/VTRemotedCoreTests"
        )
    ]
)
