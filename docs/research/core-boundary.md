# Where Rust helps Pitwall

Proposal for the [core migration](../roadmap.md#core-migration), 2026-12-15. The [contract](../core-contract.md) describes the target. Today the shell hook updates tmux pane options, the Rust host updates its own status, and Python combines observations for some clients. The CLI and web share the terminal inventory reader. The Codex App Server pilot has a separate read-only view.

## What broke

The [same 17 events](../../test/fixtures/codex-turns.txt) now run through the tmux hook in [run.sh](../../test/run.sh) and the Rust host and HTTP workspace in [pty.py](../../test/pty.py). The sequence caught a prompt replay dismissing a pending request, late events reviving a finished turn, and the two backends disagreeing on goal continuations. The PTY test also compares CLI and web after every event with tmux absent. The unread badge follows the current turn, while the last result remains reviewable after a new turn starts. A separate tmux test covers attention signalled by a Codex title while work continues.

Claude workers expose a different boundary. The terminal owner supplies recovery identity, while the worker supplies progress and the transcript that can finish its watch. Several conversations can share a directory. The session inventory also needs to distinguish an ended terminal from its replacement after resume.

## Recommendation

Keep tmux as a supported terminal backend and the dashboard as a client. Keep Rust for PTY ownership and use the extracted Rust library for lifecycle decisions. Keep existing clients and the POSIX hook while testing that library. Shipping a second permanent implementation of the same rules would keep the main source of drift.

| Boundary | Owns | Must preserve |
| --- | --- | --- |
| Source adapter | Harness events, native snapshots and title hints | Source, freshness, ordering evidence and uncertainty |
| Core | Conversation, current turn, pending request, unread result, review and watches | Exact identities, idempotence and independent facts |
| Terminal backend | Pane or PTY identity, process lifetime, input, resize, attach and detach | Revalidate target, request and input ownership at dispatch |
| Client | Filters, sort order, labels and workspace presentation | Scope and available actions. A visible tab can stay put while it works. |

Rust gives the terminal a lifetime independent of HTTP. A pure library can replay the same events deterministically without starting a terminal. Costs include distributing a native binary, versioning the local socket and stored records, and supervising a process per local terminal. A mandatory global daemon would add another failure mode to the existing tmux-only install. A new language cannot recover a missing event or establish a session identity from a folder.

## Implementation checkpoint

The PTY host now calls the dependency-free Rust lifecycle library. It supplies event ordering and time, persists status and revokes terminal control on binding changes. The CLI and web share a scoped terminal reader with independent source availability. The [working plan](../core-migration.md) tracks outstanding parity checks and the tmux integration decision.

## Local measurement

Before library extraction, one macOS run used a separate tmux socket, private temporary state and sleeping fixture processes. After one warm-up, 80 alternating calls per backend invoked the POSIX hook with the same Codex PreToolUse payload, session and turn already working. Wall time included creation of the hook process and communication with the backend. Both were checked for Working before and after the loop.

| Path | Median | p95 |
| --- | ---: | ---: |
| Hook to tmux | 16.85 ms | 18.13 ms |
| Hook to release PTY host | 11.81 ms | 13.06 ms |

For eight release hosts, median time from spawn to the initial status file was 5.44 ms. Individual RSS samples were 2480–2608 KiB after two seconds, excluding the agent. RSS includes shared pages. Initial status precedes agent readiness. The test suite was running concurrently. These numbers characterize this setup only. Measure long-running idle cost, real agent readiness and reconnect latency before choosing a default.

### Offline comparison checkpoint

A second macOS sample on the local migration checkout repeated the same 80 alternating calls per path with the suite running. The inputs were synthetic and the PTY executable was built in release mode.

| Path | Median | p95 |
| --- | ---: | ---: |
| Hook to tmux | 19.66 ms | 22.35 ms |
| Hook to release PTY host | 13.27 ms | 14.84 ms |

Eight sleeping fixtures took a median of 7.02 ms to publish initial status. Host RSS ranged from 2528 to 2656 KiB at two seconds and from 1472 to 1840 KiB after another 30 seconds. Each host accumulated at most 0.01 seconds of CPU time during that interval at the resolution reported by `ps`. These samples exclude the agent and say little about a long interactive session.

To isolate changes in the tmux path, a separate check ran the hook from `5e164bd` and the working copy against one already-working pane, alternating order for 120 calls each. Median and p95 were 20.69 and 30.41 ms for the base, 21.16 and 29.84 ms for the working copy. The medians differed by 0.47 ms. Concurrent load varied between runs. The [automated check](../../test/shadow.py) enforces the two-call budget on a repeated tool start for each harness. Wall-clock samples are descriptive.

### tmux writer decision

Use one writer per binding. Select it before dispatch. Keep the existing POSIX path for ordinary installations, including systems without Rust. Do not start a helper on each tool call. Never replay a possibly applied event through the other writer after a timeout.

The [Rust experiment](../../runtime/pty/examples/tmux.rs) takes an explicitly marked synthetic Codex pane on the private replay socket. It reads the initial binding and revision once. Each changed decision uses one tmux conditional command comparing server, pane, process, fixture version, session, harness, state, timestamp, turn, request and result generation. An unchanged decision issues no command. A missing receipt ends the writer. Tests replace a process in the same pane, change a request and switch back to POSIX for a subsequent event.

The experiment owns a stream of ordered test inputs in one process. Its clock and conversation are synthetic. It cannot adopt a running agent. Promotion requires a restart-safe state transfer, the existing hook side effects such as recovery, callbacks and plugin delivery, and measurements of a packaged executable. The client fixture verifies presentation separately. No background service or default change ships with this experiment.
