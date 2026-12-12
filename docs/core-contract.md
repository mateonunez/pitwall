# Pitwall core contract

The core owns conversation identity, lifecycle, review and recovery. Terminal backends own processes and terminal I/O. CLI, the tmux dashboard, Island and web clients render the core’s observations within their authorized scope.

[Current architecture](architecture.svg) · [Target architecture](core-architecture.svg) · [Migration plan](roadmap.md#core-migration)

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
- The private web service continues to apply its configured workspace and root scope before publishing rows or actions. A source without a verified match for that scope stays outside that view.

## Implementation

The first normalization reuses the Bash hook, tmux source and Python readers. The contract is described by observable behavior and synthetic fixtures, so a later implementation can run the same checks. Evaluate a Rust executable when the first independent runtime proves it needs a long-lived observer, serialized event handling or terminal ownership. Compare startup latency, idle cost, failure recovery and packaging on that slice before moving additional callers.
