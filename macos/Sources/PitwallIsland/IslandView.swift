import SwiftUI

struct IslandView: View {
    @ObservedObject var model: IslandModel
    let expanded: Bool
    let wide: Bool
    let attached: Bool
    let gap: CGFloat
    let cap: CGFloat
    let toggle: () -> Void
    let jump: (WorkspaceItem, String?) -> Void
    let next: (String?) -> Void
    let selectScope: (IslandModel.Scope) -> Void
    let resume: (SavedLane) -> Void
    let refresh: () -> Void
    let showOptions: () -> Void
    let setShortcut: (Bool) -> Void

    @FocusState private var focus: Focus?

    private enum Focus: Hashable {
        case search, row(WorkspaceItem.ID), collapse, options, next, refresh, clear, scope(IslandModel.Scope)
        case cancelRestore, resume
    }

    private let background = Color(red: 10 / 255, green: 10 / 255, blue: 10 / 255)
    private let surface = Color(red: 28 / 255, green: 28 / 255, blue: 28 / 255)
    private let quiet = Color(red: 38 / 255, green: 38 / 255, blue: 38 / 255)
    private let foreground = Color(red: 229 / 255, green: 231 / 255, blue: 235 / 255)
    private let muted = Color(red: 156 / 255, green: 163 / 255, blue: 175 / 255)
    private let path = Color(red: 139 / 255, green: 164 / 255, blue: 176 / 255)
    private let amber = Color(red: 245 / 255, green: 158 / 255, blue: 11 / 255)
    private let green = Color(red: 0, green: 199 / 255, blue: 88 / 255)
    private let red = Color(red: 1, green: 100 / 255, blue: 103 / 255)
    private var snapshot: PitwallSnapshot? { model.snapshot }
    private var attention: Int { snapshot?.attention ?? 0 }
    private var active: Int { snapshot?.active ?? 0 }

    private static let hasOpenMono = NSFont(name: "OpenMono-Regular", size: 12) != nil

    private func mono(_ size: CGFloat, bold: Bool = false) -> Font {
        if Self.hasOpenMono {
            return .custom(bold ? "OpenMono-Bold" : "OpenMono-Regular", size: size)
        }
        return .system(size: size, weight: bold ? .semibold : .regular, design: .monospaced)
    }

    var body: some View {
        TimelineView(.everyMinute) { context in
            VStack(spacing: 0) {
                if expanded {
                    if attached { Color.clear.frame(height: cap) }
                    details(at: context.date)
                } else {
                    capsule(at: context.date)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(expanded ? background : .black)
            .clipShape(UnevenRoundedRectangle(
                topLeadingRadius: attached ? 0 : (expanded ? 22 : 17),
                bottomLeadingRadius: expanded ? 22 : 14,
                bottomTrailingRadius: expanded ? 22 : 14,
                topTrailingRadius: attached ? 0 : (expanded ? 22 : 17)
            ))
        }
        .foregroundStyle(foreground)
        .preferredColorScheme(.dark)
        .onExitCommand(perform: expanded ? toggle : {})
    }

    private func capsule(at now: Date) -> some View {
        let quota = snapshot?.highestQuota(at: now)
        return Button(action: toggle) {
            HStack(spacing: 0) {
                compactStatus.frame(maxWidth: .infinity)

                Spacer().frame(width: gap)

                Group {
                    if let quota {
                        HStack(spacing: 5) {
                            Text(quota.provider.title).foregroundStyle(muted).font(mono(10))
                            Text("\(quota.percent)%").foregroundStyle(tint(quota))
                        }
                    } else {
                        Text("No usage data").foregroundStyle(muted).font(mono(10))
                    }
                }
                .frame(maxWidth: .infinity)
            }
            .font(mono(11, bold: true))
            .labelStyle(.compactIndicator)
            .lineLimit(1)
            .minimumScaleFactor(0.8)
            .frame(height: cap)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Pitwall Island")
        .accessibilityValue(compactAccessibilityValue(quota))
        .accessibilityHint("Open the workspace")
        .help("Open Pitwall workspace")
        .contextMenu { islandMenu }
    }

    private var compactStatus: some View {
        Group {
            if attention > 0 {
                Label("\(attention) to check", systemImage: "exclamationmark.circle.fill")
                    .foregroundStyle(amber)
            } else if active > 0 {
                Label("\(active) active", systemImage: "circle.fill")
                    .foregroundStyle(green)
            } else if snapshot?.lanes != nil {
                Label("Idle", systemImage: "circle")
                    .foregroundStyle(muted)
            } else {
                Label(snapshot == nil ? "Loading" : "Unavailable", systemImage: "circle.dotted")
                    .foregroundStyle(muted).font(mono(10))
            }
        }
    }

    private func compactAccessibilityValue(_ quota: Quota?) -> String {
        let sessions = snapshot?.lanes == nil ? "Agent lanes unavailable" : "\(active) active, \(attention) need attention"
        let usage = quota.map { "\($0.provider.title) \($0.window.title), \($0.percent) percent used" }
        return [sessions, usage ?? "Limits unavailable"].joined(separator: ". ")
    }

    private func details(at now: Date) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Image(systemName: "chevron.right")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(amber)
                    .accessibilityHidden(true)
                Text("Workspace").font(mono(15, bold: true))
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                if !model.scope.showsSaved, snapshot?.next != nil {
                    Button { activate(.next) } label: {
                        Label("Next", systemImage: "arrow.right.to.line")
                            .font(mono(11, bold: true))
                            .foregroundStyle(amber)
                            .padding(.horizontal, 8)
                            .frame(height: 24)
                            .background(surface, in: RoundedRectangle(cornerRadius: 4))
                    }
                    .buttonStyle(.plain)
                    .focusable()
                    .focused($focus, equals: .next)
                    .disabled(model.opening)
                    .help("Open the next lane waiting for you or ready for review (Command-Return)")
                }
                Button { activate(.refresh) } label: {
                    if model.refreshing {
                        ProgressView().controlSize(.mini).frame(width: 26, height: 24)
                    } else {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 10, weight: .semibold))
                            .frame(width: 26, height: 24)
                            .background(surface, in: RoundedRectangle(cornerRadius: 4))
                    }
                }
                .buttonStyle(.plain)
                .focusable()
                .focused($focus, equals: .refresh)
                .disabled(model.refreshing || model.opening)
                .accessibilityLabel(model.refreshing ? "Refreshing workspace" : "Refresh workspace")
                .help("Refresh workspace (Command-R)")
                Button { activate(.options) } label: {
                    Image(systemName: "ellipsis")
                        .font(.system(size: 11, weight: .semibold))
                        .frame(width: 26, height: 24)
                        .background(surface, in: RoundedRectangle(cornerRadius: 4))
                }
                .buttonStyle(.plain)
                .focusable()
                .focused($focus, equals: .options)
                .accessibilityLabel("Pitwall options")
                .help("Pitwall options")
                Button { activate(.collapse) } label: {
                    Image(systemName: "chevron.up")
                        .font(.system(size: 10, weight: .semibold))
                        .frame(width: 26, height: 24)
                        .background(surface, in: RoundedRectangle(cornerRadius: 4))
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .focusable()
                .focused($focus, equals: .collapse)
                .accessibilityLabel("Collapse Pitwall")
                .help("Collapse (Esc)")
                .contextMenu { islandMenu }
            }

            rule
            if wide {
                HStack(alignment: .top, spacing: 15) {
                    workspaceList
                    Rectangle().fill(quiet).frame(width: 1).accessibilityHidden(true)
                    sidebar(at: now).frame(width: 204)
                }
            } else {
                workspaceList
                rule
                sidebar(at: now)
            }
            rule
            footer
        }
        .onAppear { focus = .search }
        .onReceive(model.focusSteps) { stepFocus(forward: $0) }
        .onReceive(model.activateFocus) { if let focus { activate(focus) } }
        .onChange(of: model.scope) { focus = .search }
        .onChange(of: model.restoreCandidate) { _, candidate in
            focus = candidate == nil ? .search : .cancelRestore
        }
        .onChange(of: focus) { _, current in
            model.buttonFocused = current != nil && current != .search
            switch current {
            case .row(let id):
                model.selectedID = id
                model.controlFocused = false
            case .search, nil:
                model.controlFocused = false
            default:
                model.controlFocused = true
            }
        }
        .onChange(of: model.selectedID) { _, id in
            if case let .row(focused) = focus, focused != id { focus = .search }
        }
        .onChange(of: model.controlFocused) { _, controlFocused in
            guard !controlFocused else { return }
            switch focus {
            case .search, .row, nil: break
            default: focus = .search
            }
        }
        .padding(.horizontal, 17)
        .padding(.top, attached ? 6 : 12)
        .padding(.bottom, 16)
    }

    private func stepFocus(forward: Bool) {
        var stops: [Focus]
        if model.restoreCandidate != nil {
            stops = [.cancelRestore]
            if model.canResumeSelection { stops.append(.resume) }
        } else {
            // Arrow keys navigate the result list. Tab enters or leaves it in one step.
            stops = [.search]
            if !model.query.isEmpty { stops.append(.clear) }
            stops += IslandModel.Scope.allCases.map(Focus.scope)
            if let item = model.selectedItem, !model.opening { stops.append(.row(item.id)) }
            if !model.scope.showsSaved, snapshot?.next != nil, !model.opening { stops.append(.next) }
            if !model.refreshing, !model.opening { stops.append(.refresh) }
            stops += [.options, .collapse]
        }
        let current = focus.flatMap { stops.firstIndex(of: $0) } ?? (forward ? -1 : 0)
        focus = stops[(current + (forward ? 1 : -1) + stops.count) % stops.count]
    }

    private func activate(_ target: Focus) {
        switch target {
        case .search: break
        case .clear:
            model.query = ""
            focus = .search
        case .scope(let value):
            selectScope(value)
            focus = .search
        case .row(let id):
            if let item = model.results.first(where: { $0.id == id }), !model.opening {
                model.selectedID = id
                jump(item, snapshot?.server)
            }
        case .next:
            if !model.scope.showsSaved, snapshot?.next != nil, !model.opening { next(snapshot?.server) }
        case .refresh:
            if !model.refreshing, !model.opening { refresh() }
        case .options: showOptions()
        case .collapse: toggle()
        case .cancelRestore: model.restoreCandidate = nil
        case .resume:
            if let lane = model.restoreCandidate, model.canResumeSelection { resume(lane) }
        }
    }

    private var workspaceList: some View {
        let results = model.results
        let selected = model.selectedItem?.id
        return VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").foregroundStyle(amber).accessibilityHidden(true)
                let searchLabel = model.scope.showsSaved ? "Find a saved lane" : "Find a lane or tab"
                TextField(searchLabel, text: $model.query, prompt: Text(searchLabel).foregroundStyle(muted))
                    .textFieldStyle(.plain)
                    .focused($focus, equals: .search)
                    .accessibilityLabel(searchLabel)
                if !model.query.isEmpty {
                    Button { activate(.clear) } label: {
                        Image(systemName: "xmark.circle.fill").foregroundStyle(muted)
                    }
                    .buttonStyle(.plain)
                    .focusable()
                    .focused($focus, equals: .clear)
                    .accessibilityLabel("Clear search")
                }
            }
            .font(mono(12))
            .padding(9)
            .background(surface, in: RoundedRectangle(cornerRadius: 5))
            .overlay {
                RoundedRectangle(cornerRadius: 5)
                    .strokeBorder(focus == .search ? amber.opacity(0.75) : quiet)
                    .allowsHitTesting(false)
            }

            HStack(spacing: 5) {
                ForEach(IslandModel.Scope.allCases, id: \.self) { scope in
                    scopeButton(scope)
                }
                Spacer(minLength: 0)
                if !results.isEmpty {
                    Text("\(results.count)").font(mono(10)).foregroundStyle(muted)
                        .accessibilityLabel("\(results.count) \(results.count == 1 ? "result" : "results")")
                }
            }
            if let candidate = model.restoreCandidate {
                restoreReview(candidate)
            }
            if !model.scope.showsSaved, !results.isEmpty, let issue = snapshot?.connectionIssue {
                placeholder(issue)
            }
            if results.isEmpty {
                placeholder(emptyMessage)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 3) {
                            ForEach(results) { item in
                                resultRow(item, selected: item.id == selected)
                            }
                        }
                    }
                    .onChange(of: selected) { _, id in
                        if let id { proxy.scrollTo(id) }
                    }
                    .accessibilityLabel("Workspace results")
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var emptyMessage: String {
        if model.scope.showsSaved {
            if model.scope == .recover, snapshot?.server == nil {
                return "No tmux server. Start tmux, then refresh."
            }
            if model.readingRecovery { return "Reading recovery records…" }
            if case .failure(let error) = model.recovery { return error.localizedDescription }
        } else {
            guard let snapshot else { return "Reading workspace…" }
            if let issue = snapshot.connectionIssue { return issue }
            if snapshot.server == nil { return "No tmux server. Start tmux, then refresh." }
            if snapshot.lanes == nil && snapshot.tabs.isEmpty { return "Pitwall lanes unavailable" }
        }
        if !model.query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return "No matches" }
        switch model.scope {
        case .all: return "No open lanes or tabs"
        case .needsYou: return "No lanes waiting for you"
        case .review: return "Nothing to review"
        case .recover: return "No recoverable lanes"
        case .archive: return "No saved agents"
        }
    }

    private func scopeButton(_ scope: IslandModel.Scope) -> some View {
        let selected = model.scope == scope
        return Button { activate(.scope(scope)) } label: {
            Text(scope.rawValue)
                .font(mono(10, bold: selected))
                .foregroundStyle(selected ? amber : muted)
                .padding(.horizontal, 8)
                .frame(height: 23)
                .background(selected ? quiet : surface, in: RoundedRectangle(cornerRadius: 4))
        }
        .buttonStyle(.plain)
        .focusable()
        .focused($focus, equals: .scope(scope))
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func resultRow(_ item: WorkspaceItem, selected: Bool) -> some View {
        let status = item.lane?.status
        let isSaved = model.scope.showsSaved
        let state = item.lane?.statusTitle ?? (isSaved ? "Saved" : "Tab")
        let color = switch status {
        case .needsYou: item.lane?.urgent == true ? red : amber
        case .working: green
        case .failed: red
        default: muted
        }
        return Button { activate(.row(item.id)) } label: {
            HStack(spacing: 8) {
                Image(systemName: item.lane?.favorite == true ? "star.fill"
                      : status != nil ? "circle.fill" : isSaved ? "arrow.counterclockwise" : "terminal")
                    .font(.system(size: status == nil ? 10 : 7))
                    .foregroundStyle(item.lane?.favorite == true ? amber : color)
                    .frame(width: 10)
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.title).font(mono(12, bold: selected)).lineLimit(1)
                    Text(item.context).font(mono(10)).foregroundStyle(path).lineLimit(1)
                }
                Spacer(minLength: 8)
                Text(state).font(mono(10)).foregroundStyle(color).fixedSize()
                Image(systemName: "arrow.turn.down.right")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(selected ? amber : muted)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(selected ? quiet : surface, in: RoundedRectangle(cornerRadius: 4))
            .overlay(alignment: .leading) {
                if selected { Rectangle().fill(amber).frame(width: 2).padding(.vertical, 3) }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .focusable()
        .focused($focus, equals: .row(item.id))
        .disabled(model.opening)
        .accessibilityLabel(item.title)
        .accessibilityValue("\(item.context), \(state)")
        .accessibilityHint(isSaved ? "Review this lane before resuming"
                           : item.lane == nil ? "Open this tab in tmux" : "Open this pane in tmux")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func restoreReview(_ lane: SavedLane) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            heading("Resume \(lane.window)?")
            Text(lane.folder).font(mono(10)).foregroundStyle(path).lineLimit(1).truncationMode(.middle)
                .help(lane.folder)
            if lane.backend == "tmux", snapshot?.server == nil { placeholder("Start tmux to resume this lane.") }
            HStack {
                Spacer()
                Button("Cancel") { activate(.cancelRestore) }
                    .focusable()
                    .focused($focus, equals: .cancelRestore)
                Button("Resume") { activate(.resume) }
                    .focusable()
                    .focused($focus, equals: .resume)
                    .disabled(!model.canResumeSelection)
            }
            .font(mono(11))
            .controlSize(.small)
        }
        .padding(8)
        .background(surface, in: RoundedRectangle(cornerRadius: 4))
    }

    private func sidebar(at now: Date) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            if let lane = model.selectedItem?.lane, lane.state == "asking",
               let question = lane.question, !question.isEmpty {
                heading("Waiting for you")
                Text(question).font(mono(11)).lineLimit(wide ? 3 : 2).fixedSize(horizontal: false, vertical: true)
                    .help(question)
                if let choices = lane.choices, !choices.isEmpty {
                    Text(choices).font(mono(10)).foregroundStyle(muted).lineLimit(wide ? 2 : 1)
                        .fixedSize(horizontal: false, vertical: true)
                        .help(choices)
                }
                rule
            }
            limits(at: now)
        }
    }

    private func limits(at now: Date) -> some View {
        let layout = wide ? AnyLayout(VStackLayout(alignment: .leading, spacing: 7))
                          : AnyLayout(HStackLayout(alignment: .top, spacing: 7))
        return VStack(alignment: .leading, spacing: 8) {
            HStack {
                heading("Usage limits")
                Spacer()
                if let snapshot, !snapshot.quotas.isEmpty {
                    Text("Used").font(mono(11)).foregroundStyle(muted)
                }
            }
            if let snapshot, !snapshot.quotas.isEmpty {
                layout {
                    ForEach(Quota.Provider.allCases, id: \.self) { provider in
                        let quotas = snapshot.quotas.filter { $0.provider == provider }
                        if !quotas.isEmpty {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(provider.title).font(mono(12, bold: true))
                                ForEach(quotas) { quota in quotaRow(quota, at: now) }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(9)
                            .background(surface, in: RoundedRectangle(cornerRadius: 4))
                        }
                    }
                }
            } else {
                placeholder(snapshot == nil ? "Reading limits…" : "No cached limits from CodexBar")
            }
        }
    }

    private func quotaRow(_ quota: Quota, at now: Date) -> some View {
        let expired = quota.reset.map { $0 <= now } ?? false
        return VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(quota.window.title).foregroundStyle(muted)
                Spacer()
                Text(expired ? "—" : "\(quota.percent)%")
                    .foregroundStyle(expired ? muted : tint(quota))
                    .fontWeight(.semibold)
            }
            ProgressView(value: expired ? 0 : Double(quota.percent), total: 100)
                .tint(tint(quota))
                .controlSize(.mini)
                .accessibilityHidden(true)
            if let reset = quota.reset {
                Text(expired ? "Reset due" : "Resets in \(reset, style: .relative)")
                    .foregroundStyle(muted)
                    .lineLimit(1)
            }
        }
        .font(mono(10))
        .accessibilityElement(children: .combine)
    }

    private func tint(_ quota: Quota) -> Color {
        if quota.percent >= 95 { return red }
        if quota.percent >= 80 || quota.aheadOfPace { return amber }
        return foreground
    }

    private func heading(_ title: String) -> some View {
        Text(title).font(mono(12, bold: true)).accessibilityAddTraits(.isHeader)
    }

    private func placeholder(_ title: String) -> some View {
        Text(title).font(mono(12)).foregroundStyle(muted)
            .padding(.vertical, 6)
    }

    private var rule: some View { Rectangle().fill(quiet).frame(height: 1).accessibilityHidden(true) }

    private var footer: some View {
        Group {
            if let error = model.jumpError ?? model.shortcutError {
                Text(error).foregroundStyle(red).textSelection(.enabled)
            } else if model.opening {
                Text("Opening selection…").foregroundStyle(amber)
            } else if let notice = model.recoveryNotice {
                Text(notice).foregroundStyle(green)
            } else {
                HStack(spacing: 11) {
                    if model.restoreCandidate != nil {
                        if model.canResumeSelection { hint("⌘↵", "resume") }
                    } else if !model.results.isEmpty {
                        hint("⌃\(model.navigationLayout.down)/\(model.navigationLayout.up)", "move")
                        hint("↵", model.scope.showsSaved ? "review" : "open")
                    }
                    if !model.scope.showsSaved, snapshot?.next != nil { hint("⌘↵", "next") }
                    Spacer()
                    hint("esc", model.restoreCandidate == nil && model.query.isEmpty && model.scope == .all ? "collapse" : "back")
                }
                .accessibilityHidden(true)
            }
        }
        .font(mono(10))
    }

    private func hint(_ key: String, _ action: String) -> some View {
        Text(key).foregroundColor(amber) + Text(" \(action)").foregroundColor(muted)
    }

    @ViewBuilder private var islandMenu: some View {
        Toggle("Open with Control-Shift-Space",
               isOn: Binding(get: { model.shortcutEnabled }, set: { setShortcut($0) }))
        Button("Quit Pitwall Island") { NSApplication.shared.terminate(nil) }
    }
}

private struct CompactIndicatorStyle: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 5) {
            configuration.icon.font(.system(size: 9))
            configuration.title
        }
    }
}

private extension LabelStyle where Self == CompactIndicatorStyle {
    static var compactIndicator: Self { Self() }
}
