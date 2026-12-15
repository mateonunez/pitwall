import Foundation

enum NavigationLayout: String {
    case qwerty, colemak

    var down: String { self == .colemak ? "n" : "j" }
    var up: String { self == .colemak ? "e" : "k" }

    func offset(for key: String?) -> Int? {
        switch key {
        case down: 1
        case up: -1
        default: nil
        }
    }

    static func saved(in environment: [String: String]) -> Self {
        let config = environment["XDG_CONFIG_HOME"].flatMap { $0.isEmpty ? nil : $0 } ?? "\(NSHomeDirectory())/.config"
        let path = config + "/pitwall/settings/keyboard-layout"
        let value = try? String(contentsOfFile: path, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        return value.flatMap(Self.init(rawValue:)) ?? .qwerty
    }
}

struct Lane: Decodable, Equatable, Identifiable {
    let id: String
    let state: String
    let session: String
    let window: String
    let harness: String
    let task: String
    let monitoring: Bool?
    let failed: Bool?
    var favorite: Bool?
    var urgent: Bool?
    var folder: String?
    var labels: String?
    var question: String?
    var choices: String?
    var draft: Bool?
    var tab: String?
    var origin: String?
    var server: String?
    var agentSession: String?
    var displayState: String?
    var unread: Bool?
    var actionTarget: String?

    private enum CodingKeys: String, CodingKey {
        case id, state, session, window, harness, task, monitoring, failed, favorite, urgent, folder
        case labels, question, choices, draft, tab, origin, server
        case agentSession = "agent_session"
        case displayState = "display_state"
        case unread
        case actionTarget = "action_target"
    }

    var project: String { origin.flatMap { $0.isEmpty ? nil : $0 } ?? session }
    var isUnread: Bool { unread ?? (state == "done") }
    var needsAttention: Bool { status == .needsYou || (status == .failed && isUnread) }

    var statusTitle: String? {
        switch status {
        case .monitoring where isUnread: "Unread · Monitoring"
        case .failed where isUnread: "Failed · Unread"
        default: status?.title
        }
    }

    var status: Status? {
        switch displayState ?? legacyDisplayState {
        case "asking": .needsYou
        case "working": .working
        case "failed": .failed
        case "monitoring": .monitoring
        case "draft": .draft
        case "done": .done
        case "idle": .idle
        default: nil
        }
    }

    private var legacyDisplayState: String {
        // An older CLI may still be installed next to this Island build.
        switch state {
        case "asking", "working", "gone": state
        case _ where failed == true: "failed"
        case _ where monitoring == true: "monitoring"
        case _ where draft == true: "draft"
        default: state
        }
    }

    enum Status: Int {
        case needsYou, failed, working, monitoring, done, draft, idle

        var title: String {
            switch self {
            case .needsYou: "Needs you"
            case .failed: "Failed"
            case .working: "Working"
            case .monitoring: "Monitoring"
            case .done: "Unread"
            case .draft: "Draft"
            case .idle: "Idle"
            }
        }
    }
}

struct TerminalTab: Equatable, Identifiable {
    let id: String
    let session: String
    let window: String
    let command: String
}

struct SavedLane: Equatable {
    let sessionID: String
    let folder: String
    let session: String
    let window: String
    let harness: String
    let server: String
    let record: String
    let updatedAt: Date?
    var archiveID: String? = nil
    var backend = "tmux"
    var available = true

    static func parse(_ output: String, on server: String) -> [Self] {
        output.split(separator: "\n").compactMap { line in
            let fields = line.split(separator: "\t", omittingEmptySubsequences: false)
            guard fields.count == 9, !fields[1].isEmpty else { return nil }
            let updatedAt = Int64(fields[8]).flatMap {
                (0...253_402_300_799).contains($0) ? Date(timeIntervalSince1970: Double($0)) : nil
            }
            return Self(sessionID: String(fields[1]), folder: String(fields[2]), session: String(fields[3]),
                        window: String(fields[5]), harness: String(fields[0]), server: server, record: String(line),
                        updatedAt: updatedAt)
        }
    }

    static func parseArchive(_ output: String) throws -> [Self] {
        struct Entry: Decodable {
            let id, receiptKey, agent, name, workspace, folder, backend: String
            let updatedAt: Int64
            let available: Bool
        }
        let entries = try JSONDecoder().decode([Entry].self, from: Data(output.utf8))
        return entries.map { entry in
            let date = (0...253_402_300_799).contains(entry.updatedAt)
                ? Date(timeIntervalSince1970: Double(entry.updatedAt)) : nil
            return Self(sessionID: entry.receiptKey, folder: entry.folder, session: entry.workspace,
                        window: entry.name, harness: entry.agent, server: "", record: "", updatedAt: date,
                        archiveID: entry.id, backend: entry.backend, available: entry.available)
        }
    }
}

enum WorkspaceItem: Equatable, Identifiable {
    case lane(Lane)
    case tab(TerminalTab)
    case saved(SavedLane)

    var id: String {
        switch self {
        case .lane(let lane): lane.id
        case .tab(let tab): tab.id
        case .saved(let saved): "saved:\(saved.archiveID ?? saved.sessionID)"
        }
    }

    var lane: Lane? {
        if case .lane(let lane) = self { return lane }
        return nil
    }

    var title: String {
        switch self {
        case .lane(let lane): lane.task.isEmpty ? lane.window : lane.task
        case .tab(let tab): tab.window
        case .saved(let saved): saved.window
        }
    }

    var name: String {
        switch self {
        case .lane(let lane): lane.window
        case .tab(let tab): tab.window
        case .saved(let saved): saved.window
        }
    }

    var context: String {
        switch self {
        case .lane(let lane): Self.location(lane.project, lane.window, lane.harness.capitalized)
        case .tab(let tab): Self.location(tab.session, tab.window, tab.command)
        case .saved(let saved):
            Self.location(saved.session, saved.window, [saved.harness.capitalized,
                saved.backend == "pty" ? "Local PTY" : nil,
                saved.available ? nil : "Unavailable",
                saved.archiveID != nil ? saved.updatedAt?.formatted(.dateTime.month(.abbreviated).day().hour().minute().second()) : nil
            ].compactMap { $0 }.joined(separator: " · "))
        }
    }

    var searchable: String {
        if case .saved(let saved) = self { return "\(context) \(saved.folder)" }
        return [title, context, lane?.session, lane?.folder, lane?.labels, lane?.question, lane?.statusTitle]
            .compactMap { $0 }.joined(separator: " ")
    }

    private static func location(_ workspace: String, _ window: String, _ detail: String) -> String {
        [workspace + "/" + window, detail].filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

struct Quota: Equatable, Identifiable {
    enum Provider: String, CaseIterable {
        case codex, claude
        var title: String { rawValue.capitalized }
    }

    enum Window: String, CaseIterable {
        case fiveHours = "5h"
        case weekly = "wk"
        var title: String { self == .fiveHours ? "5 hours" : "Weekly" }
    }

    let provider: Provider
    let window: Window
    let percent: Int
    let reset: Date?
    let aheadOfPace: Bool

    var id: String { "\(provider.rawValue):\(window.rawValue)" }

    static func parse(_ output: String) -> [Quota] {
        var quotas: [String: Quota] = [:]
        for token in output.split(whereSeparator: \.isWhitespace) {
            let fields = token.split(separator: ":", omittingEmptySubsequences: false)
            guard fields.count == 5,
                  let provider = Provider(rawValue: String(fields[0])),
                  let window = Window(rawValue: String(fields[1])),
                  let percent = Int(fields[2]), (0...100).contains(percent),
                  let epoch = Int(fields[3]), epoch >= 0 else { continue }
            let quota = Quota(
                provider: provider, window: window, percent: percent,
                reset: epoch == 0 ? nil : Date(timeIntervalSince1970: TimeInterval(epoch)),
                aheadOfPace: fields[4] == "short"
            )
            quotas[quota.id] = quota
        }
        return Provider.allCases.flatMap { provider in
            Window.allCases.compactMap { quotas["\(provider.rawValue):\($0.rawValue)"] }
        }
    }
}

struct PitwallSnapshot: Equatable {
    // A successful empty list and an unavailable server are different UI states.
    var lanes: [Lane]?
    let quotas: [Quota]
    let server: String?
    var tabs: [TerminalTab] = []
    var currentPane: String?
    var connectionIssue: String?
    var navigationLayout: NavigationLayout = .qwerty

    var items: [WorkspaceItem] {
        let occupied = Set((lanes ?? []).filter { $0.status != nil }.compactMap(\.tab))
        return sessions.map(WorkspaceItem.lane) + tabs.filter { !occupied.contains($0.id) }.map(WorkspaceItem.tab)
    }

    var next: Lane? {
        let pending = distinctLanes.filter { $0.state == "asking" || $0.isUnread }
        guard let index = pending.firstIndex(where: { $0.id == currentPane }) else { return pending.first }
        guard pending.count > 1 else { return nil }
        return pending[(index + 1) % pending.count]
    }

    var sessions: [Lane] {
        distinctLanes.filter { $0.status != nil }
            .sorted {
                if ($0.favorite == true) != ($1.favorite == true) { return $0.favorite == true }
                return ($0.status?.rawValue ?? Int.max) < ($1.status?.rawValue ?? Int.max)
            }
    }

    private var distinctLanes: [Lane] {
        var seen = Set<Lane.ID>()
        return (lanes ?? []).filter { seen.insert($0.id).inserted }
    }

    var attention: Int {
        distinctLanes.count(where: \.needsAttention)
    }
    var active: Int { distinctLanes.count { $0.status == .working || $0.status == .monitoring } }

    func highestQuota(at now: Date) -> Quota? {
        quotas.filter { ($0.reset ?? .distantFuture) > now }.max {
            ($0.percent, $0.aheadOfPace ? 1 : 0) < ($1.percent, $1.aheadOfPace ? 1 : 0)
        }
    }

    static func read(pitwall: String, environment: [String: String]) -> Self {
        var environment = environment
        environment["PITWALL_FEATURE_USAGE"] = "off"
        let layout = NavigationLayout.saved(in: environment)
        let empty = "#{&&:#{==:#{window_panes},1},#{&&:#{@pitwall_empty_pid},#{==:#{@pitwall_empty_pid},#{pane_pid}}}}"
        let cached: (status: Int32, data: Data)
        do {
            cached = try IslandCommand.run("/usr/bin/env", [
                "tmux", "display-message", "-p", "server\t#{pid}:#{start_time}\t#{@pitwall_quota_data}\t#{@pitwall-keyboard-layout}", ";",
                "list-windows", "-a", "-f", "#{?\(empty),0,1}", "-F",
                "tab\t#{session_id}:#{window_id}\t#{session_name}\t#{pane_current_command}\t#{window_name}", ";",
                "list-clients", "-F", "#{?client_control_mode,,active\t#{pane_id}}",
            ], environment)
        } catch {
            return Self(lanes: nil, quotas: [], server: nil, connectionIssue: "Could not read tmux. \(error.rawValue)",
                        navigationLayout: layout)
        }
        guard cached.status == 0 else {
            return Self(lanes: nil, quotas: [], server: nil,
                        connectionIssue: cached.status == 127 ? "tmux was not found on PATH." : nil,
                        navigationLayout: layout)
        }
        let metadata = String(decoding: cached.data, as: UTF8.self)
        var result = snapshot(lanes: nil, metadata: metadata, defaultLayout: layout)
        guard let server = result.server else { return result }
        do {
            let output = try IslandCommand.run(pitwall, ["ls", "--json", "--agent-session"], environment)
            guard output.status == 0 else {
                result.connectionIssue = "Pitwall lanes unavailable. Load Pitwall in this tmux server and refresh."
                return result
            }
            let lanes = try JSONDecoder().decode([Lane].self, from: output.data)
            guard lanes.allSatisfy({ $0.server == server }) else {
                return Self(lanes: nil, quotas: [], server: nil, connectionIssue: "The tmux server changed. Refresh to reconnect.",
                            navigationLayout: layout)
            }
            result.lanes = lanes
            return result
        } catch {
            result.connectionIssue = error is IslandCommand.Failure
                ? "Could not read Pitwall lanes. \(error.localizedDescription)" : "Pitwall returned invalid lane data."
            return result
        }
    }

    static func snapshot(lanes: [Lane]?, metadata: String, defaultLayout: NavigationLayout = .qwerty) -> Self {
        let records = metadata.split(separator: "\n").map {
            $0.split(separator: "\t", maxSplits: 4, omittingEmptySubsequences: false)
        }
        let header = records.first { (3...4).contains($0.count) && $0[0] == "server" }
        let navigationLayout = header.flatMap { row in row.count == 4 ? NavigationLayout(rawValue: String(row[3])) : nil }
        let active = records.filter { $0.count == 2 && $0[0] == "active" }
        let tabs = records.compactMap { row -> TerminalTab? in
            guard row.count == 5, row[0] == "tab" else { return nil }
            return TerminalTab(id: String(row[1]), session: String(row[2]), window: String(row[4]), command: String(row[3]))
        }
        return Self(lanes: lanes, quotas: header.map { Quota.parse(String($0[2])) } ?? [],
                    server: header.map { String($0[1]) }, tabs: tabs,
                    currentPane: active.count == 1 ? String(active[0][1]) : nil,
                    navigationLayout: navigationLayout ?? defaultLayout)
    }

    static func jump(to item: WorkspaceItem?, on server: String, pitwall: String, environment: [String: String]) throws -> Int32 {
        let target = item.map { [$0.lane == nil ? "--tab" : "--pane", $0.id] } ?? ["--next"]
        let binding = item?.lane?.actionTarget.map { [$0] } ?? []
        let output = try IslandCommand.run(pitwall, ["go"] + target + [server] + binding, environment, includeErrors: true)
        let text = String(decoding: output.data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        guard output.status == 0, let pid = Int32(text), pid > 0 else {
            throw JumpError(message: text.isEmpty ? "The selection could not be opened." : text)
        }
        return pid
    }

    static func savedLanes(on server: String?, archive: Bool = false, pitwall: String,
                           environment: [String: String]) throws(JumpError) -> [SavedLane] {
        if archive {
            let arguments = ["archive", "--json"] + (server.map { ["--server", $0] } ?? [])
            let output = try recoveryCommand(arguments, pitwall: pitwall, environment: environment)
            do {
                return try SavedLane.parseArchive(output)
            } catch {
                throw JumpError(message: "Pitwall returned an unreadable archive.")
            }
        }
        guard let server else { return [] }
        let output = try recoveryCommand(["restore", "--list", "--server", server],
                                         pitwall: pitwall, environment: environment)
        return SavedLane.parse(output, on: server)
    }

    static func resume(
        _ lane: SavedLane, pitwall: String, environment: [String: String]
    ) throws(JumpError) {
        let arguments = lane.archiveID.map { ["archive", "--resume", $0] }
            ?? ["restore", "--one", lane.sessionID, "--server", lane.server, "--record", lane.record]
        _ = try recoveryCommand(arguments, pitwall: pitwall, environment: environment)
    }

    static func bookmark(_ arguments: [String], pitwall: String, environment: [String: String]) throws(JumpError) -> String {
        try recoveryCommand(["bookmark"] + arguments, pitwall: pitwall, environment: environment)
    }

    private static func recoveryCommand(
        _ arguments: [String], pitwall: String, environment: [String: String]
    ) throws(JumpError) -> String {
        let output: (status: Int32, data: Data)
        do {
            output = try IslandCommand.run(pitwall, arguments, environment,
                                           includeErrors: true, timeout: .seconds(25))
        } catch {
            throw JumpError(message: error.rawValue)
        }
        let result = String(decoding: output.data, as: UTF8.self).trimmingCharacters(in: .newlines)
        guard output.status == 0 else {
            throw JumpError(message: result.isEmpty ? "Pitwall could not complete the recovery operation." : result)
        }
        return result
    }

    struct JumpError: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

}
