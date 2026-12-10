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

@Test func resumesOnlyTheSavedRecordThatIslandListed() throws {
    let path = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: path, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: path) }
    let cli = path.appendingPathComponent("pitwall")
    let record = "grok\tsaved-1\t/tmp/A project\tmate\t0\tarchived\t0\t1\t12"
    let script = """
        #!/bin/sh
        case "$2" in
          --list)
            [ "$3" = --server ] && [ "$4" = 95:123 ] || exit 1
            if [ -n "$ARCHIVE" ]; then [ "$5" = --all ] || exit 1; else [ "$#" -eq 4 ] || exit 1; fi
            printf '%s\\n' "$RECORD" ;;
          --one)
            [ "$3" = saved-1 ] && [ "$4" = --server ] && [ "$5" = 95:123 ] &&
                [ "$6" = --record ] && [ "$7" = "$RECORD" ] || exit 1
            if [ -n "$ARCHIVE" ]; then [ "$8" = --closed ]; else [ "$#" -eq 7 ]; fi ;;
          *) exit 1 ;;
        esac
        """
    try script.write(to: cli, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: cli.path)
    let environment = ["RECORD": record]
    let lane = try #require(PitwallSnapshot.savedLanes(on: "95:123", pitwall: cli.path, environment: environment).first)
    try PitwallSnapshot.resume(lane, pitwall: cli.path, environment: environment)
    let archiveEnvironment = ["RECORD": record, "ARCHIVE": "1"]
    let older = try #require(PitwallSnapshot.savedLanes(on: "95:123", archive: true, pitwall: cli.path,
                                                        environment: archiveEnvironment).first)
    try PitwallSnapshot.resume(older, pitwall: cli.path, environment: archiveEnvironment)
}
