import Foundation
import Testing
@testable import PitwallIsland

@Test func usesTheSameKeyboardLayoutAsTmuxAndFallsBackToTheSavedPreference() {
    let active = PitwallSnapshot.snapshot(lanes: [], metadata: "server\t12:34\t\tcolemak")
    let saved = PitwallSnapshot.snapshot(lanes: [], metadata: "server\t12:34\t\t", defaultLayout: .colemak)
    let standard = PitwallSnapshot.snapshot(lanes: [], metadata: "server\t12:34\t")

    #expect(active.navigationLayout.offset(for: "n") == 1)
    #expect(active.navigationLayout.offset(for: "e") == -1)
    #expect(active.navigationLayout.offset(for: "j") == nil)
    #expect(saved.navigationLayout == .colemak)
    #expect(standard.navigationLayout.offset(for: "j") == 1)
    #expect(standard.navigationLayout.offset(for: "k") == -1)
    #expect(standard.navigationLayout.offset(for: "e") == nil)
}

@Test func reportsAttentionAndRunningSessionsInOrder() throws {
    let rows = [
        ("idle", "idle", false, false), ("gone", "gone", false, false),
        ("done", "monitoring", true, true), ("working", "working", false, false),
        ("done", "failed", true, true), ("asking", "asking", false, false),
    ]
    let json: [[String: Any]] = rows.enumerated().map { index, row in
        ["id": "%\(index)", "state": row.0, "display_state": row.1, "unread": row.2, "monitoring": row.3,
         "session": "studio", "window": "build", "harness": "codex", "task": "Review changes"]
    }
    let lanes = try JSONDecoder().decode([Lane].self, from: JSONSerialization.data(withJSONObject: json))
    let snapshot = PitwallSnapshot(lanes: lanes + [lanes[2]], quotas: [], server: nil)

    #expect(snapshot.sessions.compactMap(\.status) == [.needsYou, .failed, .working, .monitoring, .idle])
    #expect(snapshot.attention == 2)
    #expect(snapshot.active == 2)
    #expect(IslandModel.Scope.needsYou.includes(.lane(lanes[4])))
    #expect(IslandModel.Scope.review.includes(.lane(lanes[2])))
    #expect(snapshot.sessions.filter(\.isUnread).compactMap(\.statusTitle) == ["Failed · Unread", "Unread · Monitoring"])
    let acknowledged = Lane(id: "%6", state: "idle", session: "studio", window: "build",
                            harness: "codex", task: "Review changes", monitoring: nil, failed: true)
    let afterReview = PitwallSnapshot(lanes: [acknowledged], quotas: [], server: nil)
    #expect(afterReview.sessions.first?.status == .failed)
    #expect(afterReview.attention == 0)
}

@Test func readsCachedWindowsAndExcludesExpiredUsageFromTheCapsule() {
    let quotas = Quota.parse("codex:wk:40:250:ok claude:wk:36:300:short claude:5h:97:100:ok bogus codex:5h:120:0:ok")
    let snapshot = PitwallSnapshot(lanes: [], quotas: quotas, server: nil)

    #expect(quotas.map(\.id) == ["codex:wk", "claude:5h", "claude:wk"])
    #expect(quotas.last?.aheadOfPace == true)
    #expect(snapshot.highestQuota(at: Date(timeIntervalSince1970: 80))?.id == "claude:5h")
    #expect(snapshot.highestQuota(at: Date(timeIntervalSince1970: 100))?.id == "codex:wk")
    #expect(snapshot.highestQuota(at: Date(timeIntervalSince1970: 300)) == nil)
    #expect(Quota.parse("codex:5h:0:0:ok").first?.reset == nil)
}

@Test func readsWorkspaceWithTmux32ClientListOptions() throws {
    let files = FileManager.default
    let directory = files.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try files.createDirectory(at: directory, withIntermediateDirectories: false)
    defer { try? files.removeItem(at: directory) }
    let tmux = directory.appendingPathComponent("tmux")
    let script = """
        #!/bin/sh
        while [ "$#" -gt 0 ] && [ "$1" != list-clients ]; do shift; done
        [ "$#" -eq 3 ] && [ "$2" = -F ] || exit 1
        printf 'server\\t12:34\\t\\ntab\\t$1:@1\\tdemo\\tsh\\tshell\\n\\nactive\\t%%1\\n'
        """
    try script.write(to: tmux, atomically: true, encoding: .utf8)
    try files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: tmux.path)
    let pitwall = directory.appendingPathComponent("pitwall")
    let lane = #"{"id":"%1","state":"idle","session":"demo","window":"agent","harness":"codex","task":"","server":"12:34","agent_session":"first-thread"}"#
    try "#!/bin/sh\n[ \"$*\" = 'ls --json --agent-session' ] || exit 1\nprintf '%s\\n' '[\(lane)]'\n"
        .write(to: pitwall, atomically: true, encoding: .utf8)
    try files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: pitwall.path)
    let snapshot = PitwallSnapshot.read(pitwall: pitwall.path, environment: [
        "PATH": directory.path, "XDG_CONFIG_HOME": directory.path,
    ])
    #expect(snapshot.server == "12:34")
    #expect(snapshot.lanes?.first?.agentSession == "first-thread")
    #expect(snapshot.tabs.map(\.window) == ["shell"])
    #expect(snapshot.currentPane == "%1")
}

@MainActor
@Test func selectionTracksPaneAcrossStateChanges() {
    let waiting = Lane(id: "%1", state: "asking", session: "work", window: "one",
                       harness: "codex", task: "Review", monitoring: nil, failed: nil)
    let working = Lane(id: "%2", state: "working", session: "work", window: "two",
                       harness: "codex", task: "Build", monitoring: nil, failed: nil)
    let finished = Lane(id: "%1", state: "done", session: "work", window: "one",
                        harness: "codex", task: "Review", monitoring: nil, failed: nil)
    let model = IslandModel()
    model.snapshot = PitwallSnapshot(lanes: [waiting, working], quotas: [], server: nil)
    #expect(model.selectedItem?.id == waiting.id)
    model.controlFocused = true
    #expect(model.move(by: 1))
    #expect(model.selectedItem?.id == working.id)
    #expect(!model.controlFocused)
    model.controlFocused = true
    #expect(model.move(by: 1))
    #expect(model.selectedItem?.id == working.id)
    #expect(!model.controlFocused)

    model.snapshot = PitwallSnapshot(lanes: [finished, working], quotas: [], server: nil)
    #expect(model.selectedItem?.id == working.id)
    #expect(model.move(by: 1))
    #expect(model.selectedItem?.id == finished.id)
}

@MainActor
@Test func findsOriginalProjectsAndShellTabsAndCyclesPendingLanes() {
    let waiting = Lane(id: "%1", state: "asking", session: "needs-you", window: "café",
                       harness: "codex", task: "Review", monitoring: nil, failed: nil,
                       question: "Approve write?", tab: "$1:@1", origin: "mate")
    let review = Lane(id: "%2", state: "done", session: "review", window: "dotfiles",
                      harness: "claude", task: "Update config", monitoring: nil, failed: nil,
                      favorite: true, tab: "$2:@2")
    let snapshot = PitwallSnapshot.snapshot(lanes: [waiting, review], metadata: """
        server\t95:123\tcodex:wk:40:250:ok
        tab\t$1:@1\tneeds-you\tcodex\tcafé
        tab\t$3:@5\tmate\tzsh\tterminal
        tab\t$3:@6\tmate\tzsh\tconfig
        active\t%1
        """)
    let model = IslandModel()
    model.snapshot = snapshot

    #expect(snapshot.next?.id == "%2")
    #expect(model.results.map(\.id) == ["%2", "%1", "$3:@5", "$3:@6"])
    model.query = "CONFIG"
    #expect(model.results.map(\.id) == ["$3:@6", "%2"])
    model.query = "MATE cafe approve"
    #expect(model.results.map(\.id) == ["%1"])
    model.query = "mate zsh"
    #expect(model.selectedItem?.id == "$3:@5")
    model.setScope(.review)
    #expect(model.results.isEmpty)
    model.query = ""
    #expect(model.selectedItem?.id == "%2")
    model.setScope(.needsYou)
    #expect(model.selectedItem?.id == "%1")
}

@MainActor
@Test func findsRecoverableRecordsByTheirOriginalFolder() {
    let record = "grok\tsaved-1\t/tmp/A project\tmate\t0\tarchived\t0\t1\t12"
    let rows = SavedLane.parse(record + "\ninvalid", on: "95:123")
    #expect(rows.first?.record == record)
    #expect(rows.first?.server == "95:123")
    let model = IslandModel()
    model.recovery = .success(rows)
    model.setScope(.recover)
    model.query = "project grok"
    #expect(model.results.map(\.id) == ["saved:saved-1"])
    model.restoreCandidate = rows.first
    #expect(!model.move(by: 1))
    #expect(model.restoreCandidate == rows.first)
    model.query = "missing"
    #expect(model.results.isEmpty)
    #expect(model.restoreCandidate == nil)
}

@Test func countsLinkedAgentPanesOnce() {
    let first = Lane(id: "%1", state: "asking", session: "one", window: "shared",
                     harness: "codex", task: "Review", monitoring: nil, failed: nil, tab: "$1:@1")
    let link = Lane(id: "%1", state: "asking", session: "two", window: "shared",
                    harness: "codex", task: "Review", monitoring: nil, failed: nil, tab: "$2:@1")
    let snapshot = PitwallSnapshot.snapshot(lanes: [first, link], metadata: """
        server\t95:123\t
        tab\t$1:@1\tone\tcodex\tshared
        tab\t$2:@1\ttwo\tcodex\tshared
        active\t%1
        """)

    #expect(snapshot.items.map(\.id) == ["%1"])
    #expect(snapshot.attention == 1)
    #expect(snapshot.next == nil)
}
