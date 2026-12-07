import Foundation
import Testing
@testable import PitwallIsland

@Test func drainsOutputLargerThanPipeCapacity() throws {
    let result = try IslandCommand.run("/usr/bin/head", ["-c", "100000", "/dev/zero"], [:])
    #expect(result.status == 0)
    #expect(result.data.count == 100_000)
}

@Test func capsCommandOutput() {
    #expect(throws: IslandCommand.Failure.tooMuchOutput) {
        try IslandCommand.run("/usr/bin/head", ["-c", "100000", "/dev/zero"], [:], outputLimit: 256)
    }
}

@Test func timesOutACommandEvenAfterItClosesStdout() {
    #expect(throws: IslandCommand.Failure.timedOut) {
        try IslandCommand.run("/bin/sh", ["-c", "exec >/dev/null; exec /bin/sleep 3"], [:], timeout: .milliseconds(100))
    }
}

@Test func timeoutLetsAShellCleanUpAfterItsChild() throws {
    let path = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: path) }
    let command = #"trap 'printf released > "$1"; exit 0' TERM; /bin/sleep 3; exit 1"#
    #expect(throws: IslandCommand.Failure.timedOut) {
        try IslandCommand.run("/bin/sh", ["-c", command, "island-test", path.path], [:], timeout: .milliseconds(150))
    }
    #expect(try String(contentsOf: path, encoding: .utf8) == "released")
}
