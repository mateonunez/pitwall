import AppKit
import Carbon.HIToolbox
import Combine
import CoreServices
import Darwin
import SwiftUI

@main
@MainActor
final class IslandApp: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private let panel = IslandPanel(
        contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false
    )
    private let model = IslandModel()
    private var stream: FSEventStreamRef?
    private var refreshTask: Task<Void, Never>?
    private var reading = false
    private var readAgain = false
    private var expanded = false
    private var headerInset: CGFloat = 12
    private var hotKey: EventHotKeyRef?
    private var hotKeyHandler: EventHandlerRef?
    private static let shortcutID = EventHotKeyID(signature: 0x5074776c, id: 1)
    private var environment = ProcessInfo.processInfo.environment
    private let pitwall = Bundle.main.object(forInfoDictionaryKey: "PitwallCommand") as? String ?? ""

    static func main() {
        let app = NSApplication.shared
        let delegate = IslandApp()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        environment["PITWALL_FROM_ISLAND"] = "1"
        environment["PATH"] = [
            environment["PATH"] ?? "", "\(home)/.local/bin", "/opt/homebrew/bin", "/usr/local/bin",
            "/usr/bin", "/bin", "/usr/sbin", "/sbin",
        ].filter { !$0.isEmpty }.joined(separator: ":")
        panel.delegate = self
        panel.title = "Pitwall Island"
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.level = .popUpMenu
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        panel.dismiss = { [weak self] in self?.escape() }
        panel.handleKey = { [weak self] in self?.handleKey($0) ?? false }
        if UserDefaults.standard.bool(forKey: "workspaceShortcut") { setShortcut(true) }
        layout()
        refresh()
    }

    func applicationDidChangeScreenParameters(_ notification: Notification) { layout() }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        setExpanded(true)
        return false
    }

    func windowDidResignKey(_ notification: Notification) { setExpanded(false) }

    func applicationWillTerminate(_ notification: Notification) {
        removeShortcut()
        if let stream {
            FSEventStreamStop(stream)
            FSEventStreamInvalidate(stream)
            FSEventStreamRelease(stream)
        }
    }

    private func setExpanded(_ value: Bool) {
        guard expanded != value else {
            if value { refresh() }
            return
        }
        expanded = value
        if value {
            model.jumpError = nil
            model.reset()
            record(.open)
        } else if model.searched {
            record(.search)
        }
        layout()
        if value {
            panel.makeKey()
            refresh()
        } else if panel.isKeyWindow {
            panel.resignKey()
        }
    }

    private func layout() {
        guard let screen = NSScreen.screens.first(where: { $0.safeAreaInsets.top > 0 }) ?? NSScreen.main else {
            panel.orderOut(nil)
            return
        }
        let notch = IslandGeometry.notch(on: screen)
        let attached = notch != nil
        let center = notch?.midX ?? screen.frame.midX
        let gap = notch?.width ?? 22
        let cap = notch?.height ?? 34
        let compactWidth = gap + 208
        let width = min(expanded ? max(648, compactWidth) : compactWidth, screen.frame.width - 16)
        let wide = width >= 580
        let height = expanded ? min(cap + (wide ? 388 : 434), screen.visibleFrame.height) : cap
        let top = notch?.maxY ?? screen.visibleFrame.maxY - 5
        headerInset = attached ? cap + 6 : 12

        let view = IslandView(
            model: model, expanded: expanded, wide: wide, attached: attached, gap: gap, cap: cap,
            toggle: { [weak self] in
                guard let self else { return }
                setExpanded(!expanded)
            },
            jump: { [weak self] in self?.jump(to: $0, on: $1) },
            next: { [weak self] in self?.jump(to: nil, on: $0) },
            selectScope: { [weak self] in self?.selectScope($0) },
            resume: { [weak self] in self?.resume($0) },
            refresh: { [weak self] in self?.refreshByRequest() },
            showOptions: { [weak self] in self?.showOptions() },
            setShortcut: { [weak self] in self?.setShortcut($0) }
        )
        panel.contentView = NSHostingView(rootView: view)
        panel.setFrame(NSRect(x: center - width / 2, y: top - height, width: width, height: height),
                       display: true)
        panel.orderFrontRegardless()
    }

    private func handleKey(_ event: NSEvent) -> Bool {
        guard expanded else { return false }
        let modifiers = event.modifierFlags.intersection([.command, .control, .option, .shift])
        let key = Int(event.keyCode)
        if key == kVK_Tab, modifiers.isEmpty || modifiers == .shift {
            model.focusSteps.send(modifiers != .shift)
            return true
        }
        let isReturn = key == kVK_Return || key == kVK_ANSI_KeypadEnter
        if modifiers.isEmpty, (model.controlFocused && isReturn) || (model.buttonFocused && key == kVK_Space) {
            if !event.isARepeat { model.activateFocus.send(()) }
            return true
        }
        if modifiers == .control, let direction = model.navigationLayout.offset(for: event.charactersIgnoringModifiers) {
            _ = model.move(by: direction)
            return true
        }
        if modifiers == .command {
            if event.charactersIgnoringModifiers == "r" {
                if !event.isARepeat { refreshByRequest() }
                return true
            }
            if isReturn {
                guard !event.isARepeat else { return true }
                if !model.scope.showsSaved, model.snapshot?.next != nil {
                    jump(to: nil, on: model.snapshot?.server)
                } else if let candidate = model.restoreCandidate {
                    resume(candidate)
                }
                return true
            }
            switch event.charactersIgnoringModifiers {
            case "1": selectScope(.all)
            case "2": selectScope(.needsYou)
            case "3": selectScope(.review)
            case "4": selectScope(.recover)
            case "5": selectScope(.archive)
            default: return false
            }
            return true
        }
        guard modifiers.isEmpty else { return false }
        switch key {
        case kVK_Escape:
            escape()
            return true
        case kVK_Return, kVK_ANSI_KeypadEnter:
            guard model.restoreCandidate == nil else { return true }
            if let item = model.selectedItem { jump(to: item, on: model.snapshot?.server) }
            return true
        case kVK_DownArrow: return model.move(by: 1)
        case kVK_UpArrow: return model.move(by: -1)
        default: return false
        }
    }

    private func escape() {
        if model.restoreCandidate != nil { model.restoreCandidate = nil }
        else if !model.query.isEmpty { model.query = "" }
        else if model.scope != .all { selectScope(.all) }
        else { setExpanded(false) }
    }

    private func selectScope(_ scope: IslandModel.Scope) {
        model.setScope(scope)
        if scope.showsSaved {
            model.recovery = nil
            loadRecovery()
        }
    }

    private func loadRecovery() {
        let server = model.snapshot?.server
        let scope = model.scope
        guard !model.readingRecovery, scope == .archive || server != nil else { return }
        model.recovery = nil
        model.readingRecovery = true
        let pitwall = pitwall
        let environment = environment
        Task { [weak self] in
            let result = await Task.detached(priority: .utility) {
                Result {
                    try PitwallSnapshot.savedLanes(on: server, archive: scope == .archive,
                                                  pitwall: pitwall, environment: environment)
                }
            }.value
            guard let self else { return }
            model.readingRecovery = false
            if model.snapshot?.server == server && model.scope == scope {
                model.recovery = result
            } else if model.scope.showsSaved {
                loadRecovery()
            }
        }
    }

    private func resume(_ lane: SavedLane) {
        guard model.canResumeSelection, lane == model.restoreCandidate else { return }
        guard lane.archiveID != nil || lane.server == model.snapshot?.server else {
            model.restoreCandidate = nil
            model.jumpError = "The tmux server changed. Refresh before resuming."
            loadRecovery()
            return
        }
        model.opening = true
        model.jumpError = nil
        model.recoveryNotice = nil
        let pitwall = pitwall
        let environment = environment
        Task { [weak self] in
            guard let self else { return }
            defer { model.opening = false }
            do {
                try await Task.detached(priority: .userInitiated) {
                    try PitwallSnapshot.resume(lane, pitwall: pitwall, environment: environment)
                }.value
                record(.resumeRequested)
                model.restoreCandidate = nil
                if expanded, model.scope.showsSaved {
                    model.recoveryNotice = "Resume requested for \(lane.window)."
                    loadRecovery()
                }
                refresh()
            } catch {
                record(.resumeFailed)
                model.jumpError = error.localizedDescription
                model.restoreCandidate = nil
                if expanded, model.scope.showsSaved { loadRecovery() }
                refresh()
            }
        }
    }

    private func setShortcut(_ enabled: Bool) {
        if enabled {
            var event = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
            let installed = InstallEventHandler(GetApplicationEventTarget(), { _, event, info in
                var pressed = EventHotKeyID()
                guard let info,
                      GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID),
                                        nil, MemoryLayout<EventHotKeyID>.size, nil, &pressed) == noErr else {
                    return OSStatus(eventNotHandledErr)
                }
                let app = Unmanaged<IslandApp>.fromOpaque(info).takeUnretainedValue()
                return MainActor.assumeIsolated {
                    guard pressed.signature == IslandApp.shortcutID.signature, pressed.id == IslandApp.shortcutID.id else {
                        return OSStatus(eventNotHandledErr)
                    }
                    app.setExpanded(!app.expanded)
                    return noErr
                }
            }, 1, &event, Unmanaged.passUnretained(self).toOpaque(), &hotKeyHandler)
            guard installed == noErr,
                  RegisterEventHotKey(UInt32(kVK_Space), UInt32(controlKey | shiftKey),
                                      Self.shortcutID, GetApplicationEventTarget(), 0, &hotKey) == noErr else {
                removeShortcut()
                model.shortcutError = "Control-Shift-Space is unavailable."
                setExpanded(true)
                return
            }
        } else {
            removeShortcut()
        }
        model.shortcutError = nil
        model.shortcutEnabled = enabled
        UserDefaults.standard.set(enabled, forKey: "workspaceShortcut")
    }

    private func showOptions() {
        guard let view = panel.contentView else { return }
        let menu = NSMenu(title: "Pitwall options")
        let canBookmarkLane = model.selectedItem?.lane?.agentSession?.isEmpty == false && model.snapshot?.server != nil
        for (title, action, enabled) in [
            ("Bookmark selected lane…", #selector(bookmarkSelected), canBookmarkLane),
            ("Bookmark all lanes…", #selector(bookmarkAll), model.snapshot?.lanes?.isEmpty == false),
            ("Resume a bookmark…", #selector(resumeBookmark), true),
        ] {
            let item = menu.addItem(withTitle: title, action: action, keyEquivalent: "")
            item.target = self
            item.isEnabled = enabled && !model.opening
        }
        menu.autoenablesItems = false
        menu.addItem(.separator())
        let shortcut = menu.addItem(withTitle: "Open with Control-Shift-Space",
                                    action: #selector(toggleWorkspaceShortcut), keyEquivalent: "")
        shortcut.target = self
        shortcut.state = model.shortcutEnabled ? .on : .off
        let quit = menu.addItem(withTitle: "Quit Pitwall Island", action: #selector(quitIsland), keyEquivalent: "")
        quit.target = self
        // Anchor below the options and collapse controls at the trailing edge of the header.
        let offset = headerInset + 24
        let point = NSPoint(x: view.bounds.maxX - 77, y: view.isFlipped ? offset : view.bounds.maxY - offset)
        menu.popUp(positioning: nil, at: point, in: view)
    }

    @objc private func toggleWorkspaceShortcut() { setShortcut(!model.shortcutEnabled) }
    @objc private func quitIsland() { NSApp.terminate(nil) }

    @objc private func bookmarkSelected() {
        guard let lane = model.selectedItem?.lane, let session = lane.agentSession, !session.isEmpty else { return }
        saveBookmark(title: "Bookmark \(lane.window)", pane: lane.id, session: session)
    }

    @objc private func bookmarkAll() { saveBookmark(title: "Bookmark all lanes", pane: "--all") }

    private func saveBookmark(title: String, pane: String, session: String = "") {
        guard let server = model.snapshot?.server else { return }
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = "Give the bookmark a name using letters, numbers, dashes, underscores or periods."
        let field = NSTextField(string: "lanes-\(Int(Date().timeIntervalSince1970))")
        field.frame = NSRect(x: 0, y: 0, width: 240, height: 24)
        field.setAccessibilityLabel("Bookmark name")
        alert.accessoryView = field
        alert.window.initialFirstResponder = field
        alert.addButton(withTitle: "Save")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        runBookmark(["save", field.stringValue, pane, server, session]) { [weak self] in self?.showBookmarkNotice($0) }
    }

    @objc private func resumeBookmark() {
        let server = model.snapshot?.server
        runBookmark(["list"]) { [weak self] output in
            guard let self else { return }
            let names = output.split(separator: "\n").map(String.init)
            guard !names.isEmpty else { showBookmarkNotice("No manual bookmarks yet."); return }
            let alert = NSAlert()
            alert.messageText = "Resume a bookmark"
            alert.informativeText = "Pitwall opens saved conversations that aren’t already running."
            let options = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 240, height: 26), pullsDown: false)
            options.addItems(withTitles: names)
            options.setAccessibilityLabel("Bookmark")
            alert.accessoryView = options
            alert.addButton(withTitle: "Resume")
            alert.addButton(withTitle: "Cancel")
            guard alert.runModal() == .alertFirstButtonReturn, let name = options.titleOfSelectedItem else { return }
            let arguments = ["resume", name] + (server.map { ["", $0] } ?? [])
            runBookmark(arguments) { [weak self] in self?.showBookmarkNotice($0) }
        }
    }

    private func runBookmark(_ arguments: [String], success: @escaping (String) -> Void) {
        guard !model.opening else { return }
        model.opening = true
        let pitwall = pitwall
        let environment = environment
        Task { [weak self] in
            let result = await Task.detached(priority: .userInitiated) {
                Result { try PitwallSnapshot.bookmark(arguments, pitwall: pitwall, environment: environment) }
            }.value
            guard let self else { return }
            model.opening = false
            switch result {
            case .success(let output): success(output)
            case .failure(let error):
                setExpanded(true)
                model.recoveryNotice = nil
                model.jumpError = error.localizedDescription
            }
        }
    }

    private func showBookmarkNotice(_ notice: String) {
        setExpanded(true)
        model.jumpError = nil
        model.recoveryNotice = notice
    }

    private func removeShortcut() {
        if let hotKey { UnregisterEventHotKey(hotKey) }
        if let hotKeyHandler { RemoveEventHandler(hotKeyHandler) }
        hotKey = nil
        hotKeyHandler = nil
    }

    private func refresh() {
        watchLedger()
        guard !reading else { readAgain = true; return }
        reading = true
        model.refreshing = true
        let pitwall = pitwall
        let environment = environment
        Task { [weak self] in
            let snapshot = await Task.detached(priority: .utility) {
                PitwallSnapshot.read(pitwall: pitwall, environment: environment)
            }.value
            guard let self else { return }
            let serverChanged = model.snapshot?.server != snapshot.server
            if model.snapshot != snapshot { model.snapshot = snapshot }
            if model.scope.showsSaved, serverChanged {
                model.recovery = nil
                model.restoreCandidate = nil
                loadRecovery()
            }
            reading = false
            model.refreshing = false
            if readAgain {
                readAgain = false
                refresh()
            }
        }
    }

    private func refreshByRequest() {
        guard !model.opening else { return }
        model.jumpError = nil
        record(.refresh)
        refresh()
        if model.scope.showsSaved { loadRecovery() }
    }

    private enum Feature: String {
        case open, search, jump, refresh
        case jumpFailed = "jump-failed"
        case resumeRequested = "resume-requested"
        case resumeFailed = "resume-failed"
    }

    private func record(_ feature: Feature) {
        guard environment["PITWALL_FEATURE_USAGE"] != "off" else { return }
        let pitwall = pitwall
        let environment = environment
        Task.detached(priority: .utility) {
            _ = try? IslandCommand.run(pitwall, ["_island-feature", "island-\(feature.rawValue)"], environment)
        }
    }

    private func jump(to item: WorkspaceItem?, on server: String?) {
        guard !model.opening else { return }
        if case .saved(let lane) = item {
            guard lane.available else {
                model.restoreCandidate = nil
                model.jumpError = "This lane’s terminal backend is unavailable."
                return
            }
            model.restoreCandidate = lane
            model.jumpError = nil
            model.recoveryNotice = nil
            return
        }
        guard let server, server == model.snapshot?.server else {
            model.jumpError = "The tmux server changed or is unavailable. Try again."
            record(.jumpFailed)
            refresh()
            return
        }
        model.opening = true
        model.jumpError = nil
        let pitwall = pitwall
        let environment = environment
        Task { [weak self] in
            guard let self else { return }
            defer { model.opening = false }
            do {
                let pid = try await Task.detached(priority: .userInitiated) {
                    try PitwallSnapshot.jump(to: item, on: server, pitwall: pitwall, environment: environment)
                }.value
                record(.jump)
                setExpanded(false)
                activateTerminal(for: pid)
            } catch {
                record(.jumpFailed)
                model.jumpError = error.localizedDescription
                refresh()
            }
        }
    }

    private func activateTerminal(for clientPID: pid_t) {
        var pid = clientPID
        while pid > 1 {
            if let app = NSRunningApplication(processIdentifier: pid), app.activationPolicy == .regular {
                NSApp.yieldActivation(to: app)
                app.activate()
                return
            }
            // Terminal clients can sit behind a privileged login process.
            var mib = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
            var info = kinfo_proc()
            var size = MemoryLayout<kinfo_proc>.size
            guard sysctl(&mib, u_int(mib.count), &info, &size, nil, 0) == 0, size > 0 else { return }
            pid = info.kp_eproc.e_ppid
        }
    }

    // The existing hook's ledger wakes the island; the tmux snapshot supplies the current state.
    private func watchLedger() {
        guard stream == nil else { return }
        let root = environment["XDG_STATE_HOME"] ?? "\(NSHomeDirectory())/.local/state"
        let path = root + "/pitwall/ledger"
        do {
            try FileManager.default.createDirectory(atPath: path, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
        } catch { return }
        var context = FSEventStreamContext()
        context.info = Unmanaged.passUnretained(self).toOpaque()
        guard let watcher = FSEventStreamCreate(
            nil, { _, info, _, _, _, _ in
                guard let info else { return }
                let app = Unmanaged<IslandApp>.fromOpaque(info).takeUnretainedValue()
                Task { @MainActor in app.ledgerChanged() }
            }, &context, [path] as CFArray, FSEventStreamEventId(kFSEventStreamEventIdSinceNow),
            0.4, FSEventStreamCreateFlags(kFSEventStreamCreateFlagFileEvents)
        ) else { return }
        FSEventStreamSetDispatchQueue(watcher, .main)
        guard FSEventStreamStart(watcher) else {
            FSEventStreamInvalidate(watcher)
            FSEventStreamRelease(watcher)
            return
        }
        stream = watcher
    }

    private func ledgerChanged() {
        guard refreshTask == nil else { return }
        refreshTask = Task { [weak self] in
            do { try await Task.sleep(for: .milliseconds(700)) } catch { return }
            guard let self else { return }
            refreshTask = nil
            refresh()
        }
    }
}

@MainActor
private final class IslandPanel: NSPanel {
    var dismiss: (() -> Void)?
    var handleKey: ((NSEvent) -> Bool)?
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { dismiss?() }

    override func sendEvent(_ event: NSEvent) {
        if event.type == .keyDown, handleKey?(event) == true { return }
        super.sendEvent(event)
    }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        if event.modifierFlags.contains(.command), handleKey?(event) == true { return true }
        return super.performKeyEquivalent(with: event)
    }
}

private enum IslandGeometry {
    static func notch(on screen: NSScreen) -> NSRect? {
        guard screen.safeAreaInsets.top > 0,
              let left = screen.auxiliaryTopLeftArea, let right = screen.auxiliaryTopRightArea,
              right.minX > left.maxX else { return nil }
        return NSRect(x: left.maxX, y: screen.frame.maxY - screen.safeAreaInsets.top,
                      width: right.minX - left.maxX, height: screen.safeAreaInsets.top)
    }
}

@MainActor
final class IslandModel: ObservableObject {
    enum Scope: String, CaseIterable {
        case all = "All"
        case needsYou = "Needs you"
        case review = "Unread"
        case recover = "Recover"
        case archive = "Archive"

        var showsSaved: Bool { self == .recover || self == .archive }

        func includes(_ item: WorkspaceItem) -> Bool {
            switch self {
            case .all, .recover, .archive: true
            case .needsYou: item.lane?.needsAttention == true
            case .review: item.lane?.isUnread == true
            }
        }
    }

    @Published var snapshot: PitwallSnapshot?
    @Published var query = "" {
        didSet {
            if query != oldValue {
                if query.contains(where: { !$0.isWhitespace }) { searched = true }
                selectedID = nil
                restoreCandidate = nil
            }
        }
    }
    @Published private(set) var scope: Scope = .all
    @Published var selectedID: WorkspaceItem.ID?
    @Published var opening = false
    @Published var refreshing = false
    @Published var jumpError: String?
    @Published var shortcutError: String?
    @Published var shortcutEnabled = false
    @Published var readingRecovery = false
    @Published var recovery: Result<[SavedLane], Error>?
    @Published var restoreCandidate: SavedLane?

    var canResumeSelection: Bool {
        guard let lane = restoreCandidate, lane.available, !opening else { return false }
        return lane.backend == "pty" || snapshot?.server != nil
    }
    @Published var recoveryNotice: String?
    @Published var controlFocused = false
    let focusSteps = PassthroughSubject<Bool, Never>()
    let activateFocus = PassthroughSubject<Void, Never>()
    var buttonFocused = false
    private(set) var searched = false
    var navigationLayout: NavigationLayout { snapshot?.navigationLayout ?? .qwerty }

    var results: [WorkspaceItem] {
        let terms = query.split(whereSeparator: \.isWhitespace)
        let items = scope.showsSaved ? ((try? recovery?.get()) ?? []).map(WorkspaceItem.saved) : snapshot?.items ?? []
        let matches = items.filter { item in
            guard scope.includes(item) else { return false }
            let haystack = item.searchable
            return terms.allSatisfy { haystack.localizedStandardContains(String($0)) }
        }
        let name = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty else { return matches }
        func exact(_ item: WorkspaceItem) -> Bool {
            item.name.compare(name, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame
        }
        return matches.sorted { exact($0) && !exact($1) }
    }

    var selectedItem: WorkspaceItem? {
        let results = results
        return results.first(where: { $0.id == selectedID }) ?? results.first
    }

    func setScope(_ value: Scope) {
        scope = value
        selectedID = nil
        restoreCandidate = nil
        recoveryNotice = nil
        jumpError = nil
    }

    func reset() {
        query = ""
        searched = false
        setScope(.all)
        controlFocused = false
        buttonFocused = false
    }

    func move(by offset: Int) -> Bool {
        guard restoreCandidate == nil else { return false }
        let results = results
        guard !results.isEmpty else { return false }
        let index = results.firstIndex(where: { $0.id == selectedID }) ?? 0
        selectedID = results[min(max(index + offset, 0), results.count - 1)].id
        if controlFocused { controlFocused = false }
        return true
    }
}
