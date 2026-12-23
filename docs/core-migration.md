# Pitwall core migration

Working plan · 2026-12-15 · [Contract](core-contract.md) · [Target diagram](core-architecture.svg) · [Runtime trade-offs](research/core-boundary.md)

The goal is to follow the same conversation from prompt to review and recovery with tmux, with a local PTY, or with both running. A client must be able to tell what is happening, which actions are available and which source can confirm them. One terminal owns each input stream. A conversation may have several observations.

## Current boundary

The normal installation still uses tmux. The [standalone dashboard](core-contract.md#standalone-dashboard) is opt-in. The opt-in Codex PTY host uses [pitwall-core](../runtime/core/src/lib.rs) for lifecycle and review. Both the CLI agent inventory and the web workspace use [one reader](../lib/pitwall_sessions.py) for terminal observations. The tmux hook still owns its state. The PTY trial advanced ahead of the common lifecycle work in the [original roadmap](roadmap.md#core-migration).

| Area | What works today | What still needs to pass |
| --- | --- | --- |
| Agent state | Codex turn replay runs through the tmux hook, the Rust core and a running PTY. Offline replay also checks a parked Claude worker, failure outcomes, Hermes gateway events and replacement approvals. tmux still resolves workers and gateways. | Check missed events, partial identity and concurrent updates across clients. Preserve title-only attention without granting approval rights. |
| Discovery | `pitwall sessions` reads tmux and configured native sources. Desktop presence and the read-only App Server pilot have separate evidence. | Reconcile observations only on verified agent and conversation identity. A folder match alone cannot authorize control. |
| Web and iPhone | Scoped workspace and terminal views, filters, Review, launch, saved agents and source health. The native iPhone client opens the web terminal. | Device acceptance after backgrounding, a source outage and a reconnect. Revalidate alerts and project boundaries. |
| CLI, dashboard and Island | `ls`, the default dashboard and live Island lanes use tmux. The standalone dashboard can open Local PTY lanes. Island can also load the shared recovery archive. | Show native observations where supported. Keep tmux-only navigation and actions tied to tmux. Check selections, shortcuts and linked panes. |
| Terminal control | tmux and opt-in PTY support input. The PTY host can outlive the web service. | Recheck delivery after backgrounding on a physical device. |
| Recovery | The archive combines inactive conversations. Named bookmarks and workspace recipes still use tmux. | Check a cold start and downgrade with real agent histories before rollout. |
| Other surfaces | Review changes and Projections, Neovim, plugins, usage, alerts, labels, worktrees, tabs and Automanaged retain existing integration paths. | Recheck those paths on each compatible backend. Document unsupported operations and keep existing keys and formats. |

## Delivery order

Keep one draft PR. Each row is a separately testable increment. Record local verification, CI and physical device checks separately. A local pass applies to that checkout only.

| Step | State | Exit check |
| --- | --- | --- |
| 1. Baseline | In place for the existing tmux suite | Run the isolated integration suite, capture regressions, keep the old install usable, and record coverage gaps above. |
| 2. Extract lifecycle | Local PTY integrated | Rust tests pass without tmux. Replaying the same 17 events through both adapters agrees on state. Test result identity, unread, review and request ownership independently. |
| 3. Share views | CLI and web terminal reader integrated locally | Lose each source in turn. Keep healthy scoped observations, surface availability and reject stale actions. Then compare state, counts and review on dashboard, Island and iPhone. |
| 4. Move tmux decisions | Isolated decision trial complete | Replayed unordered permissions and partial child identities. Compared client counts. Selected one conditional writer per binding. Keep POSIX on installed tmux while the native writer is test-only. |
| 5. Unify actions and recovery | Isolated recovery checks implemented | Test each capability against exact runtime, conversation and request or result. Restore after an isolated server or host exit. Keep legacy saved data readable by the previous version. |
| 6. Qualify rollout | Local macOS trial in progress | Exercise tmux only, PTY only and mixed setups on macOS and Linux where supported. Verify physical iPhone and Island, cold start, idle cost, packaging, downgrade and synthetic screenshots. Record the decision on defaults before release. |

## Portability across the suite

A terminal emulator displays a client. A multiplexer manages windows, panes and focus. A terminal host owns the running process, screen and input lease. The agent supplies conversation and turn evidence. tmux currently fills several of these roles. A new emulator can run the standalone client through a normal interactive TTY before it has any window integration.

| User workflow | Shared behavior | Optional integration and acceptance check |
| --- | --- | --- |
| Find a lane in the CLI, dashboard, Web, Island or editor | Apply the authorized scope, preserve source health and use the exact observation ID for selection. Show unread independently of work. | Add focus only if the destination can be verified. Test duplicate folder names, linked panes, resorting and unavailable sources. |
| Read and respond from a terminal or phone | Preview without taking input. The owner checks the current binding, request and lease. A read acknowledges a particular result. | Test two clients, a replaced question, a disconnected writer, a stale result and a reconnect. Never retry an uncertain input. |
| Save and reopen a project | Keep conversation identity, bookmark revision and recovery separate from the current layout. | Restore tabs and splits only with a compatible manager. Test missing folders, active conversations and an older saved record. |
| Use project tools | Resolve repository scope from the selected project. Keep Review, Projections, diff and editor commands independent of pane numbering. | Gate window creation or focus separately. Test parent folders, several repositories and unavailable tools. |
| Check usage, alerts and extensions | Keep local feature IDs and lifecycle events independent of the UI. Honor opt-out. Reuse the plugin process contract. | Verify one count per action, no prompts or paths, offline behavior, and no duplicate notification when multiple clients observe one result. |

**Rollout order.** First run the standalone dashboard against the same Local PTY host as Web. Then compare read-only state and counts across the dashboard, Island and Web in a mixed registry. Move one verified action at a time, beginning with favorite and mark read. Follow with recovery, project tools and plugin views. Keep the existing tmux palette until its shortcuts, selections, settings and extension workflows have replacements. A second multiplexer should first prove discovery, stable identity and guarded focus on a disposable workspace. Enable input only when ownership and stale-target rejection are demonstrated.

**Current pilot.** The standalone dashboard reads one explicitly selected private registry. It shares the Local PTY inventory, screen filter and host actions with the existing clients. It has no dependency on a terminal brand, a web listener or a tmux pane. The tmux palette remains the only dashboard with workspace management, settings and plugin views. The standalone client has no implicit access to the tmux inventory. A user with local filesystem access to the registry sees all its lanes, independent of any narrower web scope.

## Comparing lifecycle decisions

The [replay](../test/shadow.py) sends synthetic events to the POSIX hook in a private tmux server. A [Rust example](../runtime/pty/examples/shadow.rs) independently processes the same facts in memory. It has no access to the server through the test environment. The test compares the expected state, conversation, unread flag, failure outcome, active delegate count, monitor count and changes of request and result identity after each event. Local clocks and process IDs can differ, so the first distinct identity on each side is 1, the next is 2, and so on.

The current set covers 194 observations in 25 traces. A worker fixture gives tmux a background job with no pane hint and gives Rust its expected interactive owner. The recovery record must still belong to that owner. The Hermes fixture uses its existing binding without a pane hint. These cases check routing in tmux and lifecycle after resolution in Rust. Only Codex runs in the local PTY pilot.

| Regression | Check |
| --- | --- |
| Repeated permission events kept an old answer valid. | Replace an explicit request in the same turn and without a turn. A reminder keeps the current ID. A paused write loses to a newer permission or foreground generation. |
| An unknown child closed a group with missing IDs. | Keep the group active until a named child or a parent snapshot supplies sufficient evidence. |
| A late child closed a newer group of the same size. | Start a new foreground turn and change the delegate ID. The old child cannot complete it or clear the current watch. |
| An idle hint or failure overtook the next prompt. | Pause each hook before its write. Advance the foreground generation without changing the state label. Both delayed writes must be rejected. |
| A passive monitor can coexist with an unread result. | Complete the last delegate, expire a native monitor and replay its snapshot. A shell wait survives and reading the result preserves its watch. |
| A second SessionStart reset a live lane to Idle. | Working, Asking and an unread result survive a repeat binding. A pending restore has its own confirmation path. |
| A newer turn inherited the old question. | Replace the approval while still Asking. Clear the old question, choices and urgency. Reject the old answer even with the current timestamp. Both HTTP terminals reject stale input with 409. |
| The PTY missed a tool start before the first prompt. | An unkeyed PreToolUse starts work on a bound session without a known turn. A late tool finish cannot reopen that PTY result. |
| A second Stop recreated an acknowledged result or hid a failure. | Run `pitwall seen`, repeat Stop without a turn ID and check the same result stays read. A new prompt can complete normally. A repeated Stop preserves the failure badge while unread. |
| Disabling urgency still armed a timer. | Check that zero suppresses escalation and the new question is still captured. |

The [background rules](../runtime/core/src/background.rs) take normalized observations from an adapter. Read the foreground generation before collecting a snapshot, then submit it with the session ID. An absent task list keeps the last known delegates. An explicit empty list clears them. The adapter supplies a stable source and monitor key and a deadline. An identical snapshot cannot extend the watch.

The replay measures raw hook state without attached viewers. Title hints, viewer-based acknowledgements and delayed callbacks have separate tmux tests. See [lane state](lane-state.md) for the limits of identity and ordering evidence.

### Step 4 acceptance

- The [shared fixture](../test/fixtures/lane-states.json) has six distinct lanes. The CLI and web snapshot preserve each state, monitor and unread flag. The dashboard renders 2 needing attention, 2 active and 3 unread even with a linked window. The shared web and iPhone filters and the Swift Island model check the same fixture. An unread failure and a monitored result each qualify for two filters.
- The [native experiment](../runtime/pty/examples/tmux.rs) applies the 17 Codex events to a dedicated test pane and checks the published state and request presence after each. It rejects missing and unknown fixture versions, a changed request and a replacement process. After the writer stops, POSIX keeps the closed turn closed and handles a fresh prompt.
- Select the writer before dispatch. The installed hook stays POSIX. The Rust executable is a Cargo example with in-memory ownership of a synthetic trace. It does not install hooks or support restoring writer state after restart. [Integration decision](research/core-boundary.md#tmux-writer-decision).

### Step 5 acceptance

- [Local terminals](../test/pty.py) use the same selection for an ended lane and Saved agents. Change a folder within the allowed scope or remove host execute permission and verify that the old action fails. Restart the web service on its assigned port and retry the original request. The synthetic agent counts one prompt delivery across restart, host loss and recovery. A separate local test killed a dispatch process after prompt delivery and before acknowledgement. The restarted service returned HTTP 503 for that receipt and retained the live terminal.
- Kill the private tmux server and race two archive clients on the same ended Local PTY conversation. Exactly one host starts. [Registry checks](../test/sessions.py) cover an incomplete legacy launch, an exec failure, a stale predecessor and an interrupted reservation. A corrupt record with evidence of a possible host still blocks dispatch.
- [Bookmark checks](../test/bookmarks.py) race two clients on a legacy tmux snapshot, confirm one pane, restore a fleet with a missing folder, and exercise rename, cancellation and deletion in the real dashboard. [HTTP checks](../test/mobile.py) cover stale revisions, scope, request receipts and interrupted delivery. Bookmark resume reports open, pending and unavailable conversations separately. The dashboard can rename or delete an inactive tmux recovery record after rechecking the selected row. The commands preserve agent histories and the existing file layout. The reader from `d04ef20` could still list both nine- and ten-field fixtures after renaming their bookmarks and saved lanes.
- The web flow uses **Bookmarks → ⋯**. Chromium at 1280 px and WebKit at 390 px exercised save, rename, cancel and delete with synthetic data. Both browsers also reopened the original conversation after killing its isolated host. Island still uses the shared archive and its existing tmux bookmark actions. Step 6 covers physical devices and the rollout decision.

## Local checkpoint · 2026-12-15

- The isolated suite passed on macOS, including tmux and the dashboard, inventory, bookmarks, mobile, Rust and Swift. The Island bundle built. Expo exported the iOS bundle. Chromium at 390 and 1280 pixels retained the tmux lane while the PTY directory was unavailable and cleared the warning after recovery.
- After the recovery path fix, focused hook tests and debug and release PTY integration runs passed. The two terminal adapters produced matching state, unread flags and request and result identity changes across the synthetic trace. After tmux stopped, the scoped archive kept the tmux conversation visible while a separate PTY conversation resumed.
- The offline replay passed with the default shell and with `dash`. A separate local race check paused a permission hook before its conditional write, delivered a newer request and released the older hook. All five runs kept the newer request and rejected escalation for the old one.
- [Hook timings and idle samples](research/core-boundary.md#offline-comparison-checkpoint) cover the release build. The [writer decision](research/core-boundary.md#tmux-writer-decision) keeps the tmux installation usable without a native executable.
- These checks used synthetic agents. Physical iPhone, the installed Island, real agent acceptance on this revision and remote CI remain separate checks.

## Verification and rollback

- Run `cargo test --locked --manifest-path runtime/core/Cargo.toml` for terminal-independent decisions. The [PTY adapter test](../runtime/pty/src/main.rs) maps the [shared events](../test/fixtures/codex-turns.txt) into that library.
- To repeat only the comparison, run `cargo build --locked --manifest-path runtime/pty/Cargo.toml --example shadow --example tmux --target-dir runtime/pty/target` and `python3 -I test/shadow.py runtime/pty/target/debug/examples/shadow`. The test also counts tmux calls on an unchanged tool start for each harness.
- Run `sh test/run.sh` with Cargo and Node 22+ present. This includes isolated tmux, [sessions](../test/sessions.py), [HTTP and PTY](../test/pty.py), [bookmarks](../test/bookmarks.py), [mobile](../test/mobile.py) and shared UI tests. Check the log for actual execution of optional suites.
- On macOS, run `swift test --package-path macos`, `bin/pitwall island --check` and `bin/pitwall island --build-only`. Validate the release PTY binary separately with `python3 -I test/pty.py runtime/pty/target/release/pitwall-pty` after the [release build](core-contract.md#local-pty-trial).
- Keep tests on separate sockets and private state. Use synthetic data for screenshots. Test process loss with test hosts only. Preserve existing lanes, agent configuration and saved records.
- Stop promotion on a misdirected action, duplicate input, lost review, visible out-of-scope lane or incompatible record. Revert the affected client to its previous reader. For the PTY pilot, reconnect existing hosts with a compatible web service and the same state directory. Use the existing tmux configuration for new lanes. Never delete state or start a second writer to recover a missing observation.

The tmux integration method is still open. The ordinary hook must stay within two tmux calls on an unchanged event, with no new subprocesses. A mandatory daemon needs evidence on idle cost, failure isolation and recovery before adoption.
