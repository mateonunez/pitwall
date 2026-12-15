# Pitwall core contract

The core owns conversation identity, lifecycle, review and recovery. Terminal backends own processes and terminal I/O. CLI, the tmux dashboard, Island and web clients render the core’s observations within their authorized scope.

[Current architecture](architecture.svg) · [Target architecture](core-architecture.svg) · [Migration plan](core-migration.md)

## Session inventory

`pitwall sessions --json` is the current local read interface. [Its contract tests](../test/sessions.py) exercise the same inventory used by the command.

| Field | Contract |
| --- | --- |
| `sources` | Each source reports `available`, `unavailable` or `unsupported`. A successful empty read is available. A failed read contributes no rows and leaves the other sources readable. |
| `sessions[].source` and `id` | Together they identify one observation. The tmux ID includes the server generation and pane ID. A pane linked into several workspaces appears once. |
| `sessions[].agent` and `conversation` | Correlate a conversation within the same host and harness store, using the harness conversation ID when observed. `conversation: null` means unbound. Folder, title and pane proximity may help discovery in the legacy adapter. Correlation in the core requires an exact identity. |
| `sessions[].name` | Optional display name. Changes to a name never change identity. |
| `sessions[].state` | Known tmux display states are `asking`, `working`, `done`, `failed`, `draft`, `monitoring` and `idle`. `null` means the source has presence evidence only. |
| `sessions[].unread` and `monitoring` | Independent facts reported by the tmux source. A monitored lane can still have an unread result. A source may omit facts that it cannot observe. |

Two sources can contribute observations of the same conversation. The current inventory returns both observations and their correlation key. An action stays tied to the observation that owns its execution target. The Desktop pilot discovers presence through local writer locks. It cannot determine whether a turn is active or waiting. The tmux source computes the [lane presentation](lane-state.md) at the read boundary for the CLI inventory, tmux dashboard, Island and mobile workspace. `pitwall ls --json` keeps the effective pane state in `state` and adds `display_state` and `unread`. The workspace API publishes the shared presentation in `state`, alongside `unread` and `monitoring`.

The opt-in `codex-app-server` source samples loaded-thread metadata over an explicit local Unix socket. Idle and active states map to `idle` and `working`. Either native wait flag maps to `asking`. A system error maps to `failed`. This pilot does not infer a review result from an idle snapshot. The scoped web pilot publishes the same display state under a stable, opaque conversation key.

## Lifecycle and review

This is the migration contract for the first native session pilot. The live pane contract in [Lane state](lane-state.md) applies to today’s consumers.

- A lifecycle update addresses an exact harness conversation and, for turn-scoped changes, a specific turn. The source supplies an ordering or reconciliation boundary. A duplicate update is harmless. A late stop or approval resolution cannot change a newer turn or request. Where a source cannot order its updates, recover from an authoritative snapshot before applying ambiguous changes.
- Confirmed native lifecycle evidence takes precedence for the conversation and turn it covers. The tmux adapter supplies lifecycle evidence for conversations still using the legacy path. Screen titles can signal attention for the live pane without creating or merging conversation identities.
- A source disconnect leaves its live state unverified. A reconnect reconciles from the source before actions become eligible again. A missing observation during a failed read conveys no completion, cancellation or departure.
- A result has an identity separate from the current turn. Review and read acknowledgements address that exact result. A new turn can run while an older result remains unreviewed. A stale acknowledgement cannot clear a newer result.
- Persist only the identities and lifecycle facts the core needs for recovery. Keep the existing hook budget and write on meaningful transitions. Keep prompts, responses and terminal streams out of this lifecycle record.

## Actions and recovery

- Each client shows the actions the owning runtime supports within the caller’s authorized scope. Opening a native conversation, attaching a terminal, inserting text, answering a pending request and reviewing a result each have their own target and preconditions.
- Resolve and recheck the target at dispatch. A pane jump or terminal input validates the server generation, the pane and the expected conversation where known. Approval and review actions validate the exact request or result. A moved or reused pane fails a stale request whenever its expected binding no longer matches.
- For a tmux lane, the adapter binds the action to the server generation, pane ID, pane process, harness and tracked session. The dashboard keeps that binding while a message is being composed. Island passes the binding from the selected snapshot. Web and iPhone use opaque conversation keys. A terminal opened for a specific request loses input when that request changes.
- Keep input delivery tied to the existing receipt and its exact request. A lost acknowledgement leaves delivery uncertain until reconciled. A retry of the same receipt is a status check and must never replay uncertain input.
- Restore and bookmarks refer to a conversation. tmux layout, pane position and the native launch method belong to the owning adapter. Preserve existing saved records and names through the migration. Resume confirmation comes from the requested conversation checking in. A confirmed recovery opens a link that still requires the reported conversation.
- An ended Local PTY lane and its archive entry use the same opaque selection in the web client. Both submit `saved` and `request` to `/api/lane/restore`. Reload an older pilot client before resuming. Refresh the selection if the terminal, conversation, project path, name, workspace or saved timestamp changes. The PTY adapter rechecks the previous row under its launch lock.
- A request reserves its Local PTY directory before the host starts. A failed exec can release the reservation. Once dispatch may have occurred, keep the reservation even if the web service disappears. A request without an initial host status stops masking its predecessor after the startup grace period. A resume carries only the saved conversation ID.
- Manual bookmark edits in the dashboard and web use the selected snapshot revision. Rename preserves the existing record files. Delete removes only the named snapshot. A changed snapshot requires a fresh selection. Existing nine- and ten-field records remain readable.
- The private web service continues to apply its configured workspace and root scope before publishing rows or actions. A source without a verified match for that scope stays outside that view.

## Implementation

The Rust [lifecycle library](../runtime/core/src/lib.rs) owns turn state, pending request revisions, unread and review for the opt-in local PTY. It receives time and turn ordering from the caller. The host validates Codex identifiers, supplies UUIDv7 timestamps, owns terminal control and persists the existing status format. A hook without a stable permission ID cannot prove whether two permission events are the same request. The host revokes control on each such event. The POSIX tmux hook remains a separate writer for its own panes.

The [offline comparison](core-migration.md#comparing-lifecycle-decisions) checks the POSIX writer against a Rust replay with synthetic inputs. Terminal adapters resolve ownership first. A failure applies to running work and stays attached to its result until another result or binding replaces it. The comparison adds no production hook process.

The [shared terminal reader](../lib/pitwall_sessions.py) applies scope before deduplicating linked panes and hiding replaced terminals. The CLI agent list requires a known harness. Web can preview a scoped pane while its harness is still unknown. Terminal workspace snapshots include a `sources` map for tmux and configured local PTY. A failed source contributes no rows. If every configured terminal source fails, the workspace returns HTTP 503. The Codex App Server pilot remains separate.

See the [runtime assessment](research/core-boundary.md) for shared turn tests, local measurements and implementation trade-offs.

### Local PTY trial

The web workspace can launch a Codex lane using the opt-in Rust PTY host. The host owns the
terminal, handles input and size changes, and keeps a bounded screen and scrollback in memory.
The Python web service can restart and reconnect to the same host through the private Unix
socket. The lane's opaque terminal ID is separate from the Codex conversation identity.

```sh
cargo build --release --locked --manifest-path runtime/pty/Cargo.toml
bin/pitwall mobile --control --exact-root /absolute/path/to/project \
  --pty-host "$PWD/runtime/pty/target/release/pitwall-pty" \
  --pty-state "$HOME/.local/state/pitwall/pty"
```

Choose **Local PTY** under **New agent → Terminal**. When both hosts are available, **tmux**
is the default. **Start with prompt** supplies the initial prompt as a local Codex CLI argument.
Pitwall stores its digest in the launch receipt. Run `pitwall sessions --pty-state "$HOME/.local/state/pitwall/pty"` to inspect
the PTY source from the CLI. Keep the state directory private and use a short path for Unix
socket names. Web access uses the same workspace scope, origin and input ownership checks as
existing terminals. The PTY host owns the input lease across web instances and expires it
after a disconnect.

The trial requires Codex with `--no-daemon` support. Codex events reach this source through
the installed and trusted Pitwall Codex hooks. With the hooks active,
Pitwall can show Waiting, Working and Review. A process without observed hooks shows **Live**.
When the process exits, the lane is **Ended**. **Resume** uses the exact Codex conversation
ID when Pitwall observed it. It opens a new terminal with the conversation saved by Codex.
The old terminal screen exists in memory only while its host runs.

### Standalone dashboard

With a release host built as above, choose an existing private registry or create an empty one.

```sh
state="$HOME/.local/state/pitwall/pty"
mkdir -p -m 700 "$state"
bin/pitwall dash --pty-state "$state" --pty-host "$PWD/runtime/pty/target/release/pitwall-pty"
```

Use a normal interactive terminal with Python 3.9+ and curses. The dashboard reads every lane in that registry. Use the same Codex home and trusted hook configuration as the host for resume. Omitting `--pty-host` disables launch and resume. Live terminals still accept input after an explicit attach.

- Type to filter. Move with arrows, Ctrl-J/K or Ctrl-N/E. Press Enter to attach, then Ctrl-] to return. An existing writer retains control.
- To mirror a Ctrl-T prefix, set `PITWALL_TERMINAL_PREFIX=C-t` in the standalone client profile. Inside a lane, press Ctrl-T then Space or lowercase t to return to the dashboard. Press Ctrl-T twice for a literal Ctrl-T. The default has no prefix.
- Press → then * to toggle favorite, or → then K to mark read (lowercase k with Colemak). The host rejects a changed result. Esc backs out of actions, search and the dashboard in turn.
- With a host and Codex available, → then a starts Codex in the selected project after confirmation. With no lane selected it uses the current directory. Tab switches to Archive. Enter followed by y resumes a saved conversation there. An ended process without a conversation ID cannot resume.
- Use `pitwall features` in the same state environment to inspect local counters. Dashboard opens, searches, favorites and read actions use fixed `pty-` names. Refreshes and preview text stay out of the counters. Set `PITWALL_FEATURE_USAGE=off` before starting the client and host to disable their counters.

See [portability across the suite](core-migration.md#portability-across-the-suite) for the remaining client and multiplexer checks.
