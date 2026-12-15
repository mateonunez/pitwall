# Lane state contract

The effective pane state in tmux is the source for `pitwall ls --json`, the dashboard, Island and the mobile service. The lane is identified by its pane within the tmux server. A tab can hold multiple lanes or be linked into more than one workspace.

| Field | Meaning |
| --- | --- |
| CLI `state` | Effective pane state. `done` means the current result is unread. A watcher or failed turn can coexist with that state. |
| CLI `display_state`, mobile `state` | The shared presentation. Asking and working take precedence. An unread failure shows as Failed. Other idle or unread lanes with a watcher show as Monitoring. Draft applies to idle lanes with unsent input. |
| CLI and mobile `unread` | True for an effective `done` lane, including an unread failure or a completion with a running watcher. |
| CLI and mobile `monitoring` | The background watcher is active. The flag can coexist with foreground work, a request or an unread result. |
| CLI `session`, mobile `workspace` | The physical tmux session in this view. The recorded project origin can differ. |
| CLI `origin`, mobile `project` | The recorded home of a routed tab. Mobile uses the current workspace as a fallback for older or untracked tabs. |

The **Unread** filter on web, iPhone and Island and **F2 Unread** in the dashboard select unread lanes in their current scope. They count a linked pane once. In the workspace list, a lane appears once in its primary group. A monitored result appears in Active on mobile and Monitoring in tmux, with **Unread · Monitoring** on the row. The mobile Unread filter shows all unread lanes under a single count. **Needs you** includes outstanding requests and unread failures. The same unread failure also matches Unread. A tmux workspace pill counts the panes in that physical workspace. Its checkmark counts successful unread results and its cross counts unread failures when Automanaged is on.

Routing moves a whole tab. Blocking requests take priority across panes, followed by foreground work, monitoring, unread results, drafts and idle. Visible tabs and tabs linked into multiple workspaces stay in place. In single-pane managed tabs, Pitwall uses the tracked agent state when tmux reports a shell wrapper. This also keeps an unread result routable after an agent returns to its shell without an end event. After acknowledgement the tab can move to Idle. Ordinary shells and mixed agent and shell tabs stay in their workspace.

Claude can display a background job in an interactive session. Pitwall matches the worker’s job ID to a single live session’s `parkedJobId` and verifies the owner’s session, tmux window and pane. The lane keeps the interactive conversation for recovery. A busy worker counts as **Working** until it finishes or needs input. A shell left running after the turn does not extend it. Automanaged rechecks the local session records on workspace changes to recover missed transitions. Pending approvals take precedence over a busy status. For a worker watch, Pitwall matches terminal notifications in the worker’s transcript by worker session and task ID. This leaves the interactive session’s transcript and recovery record intact.

For Claude, a new prompt advances the foreground generation even when the lane stays in **Working**. An idle notification or failure that started before the new prompt cannot settle it. If all active children have IDs, a completion must belong to that group. A child can finish before the parent reports its first task list. The next parent snapshot excludes those finished children. With partial IDs, the adapter falls back to counts and cannot disambiguate equally sized groups.

A tmux recovery checkpoint uses the event’s project directory when supplied. If the event omits it, the hook prefers the resolved pane’s absolute path over the hook process’s own directory. This keeps a daemon’s working directory from moving a saved conversation outside its project.

A repeated SessionStart for the same bound session preserves ongoing work, a question or an unread result. A pending restore still needs confirmation. When a newer Codex turn asks while another question is pending, the new question gets its own request ID and waiting time. The previous answer and escalation callbacks no longer apply. Setting `urgent-after` to zero disables escalation for new requests.

For Codex events with turn IDs, a repeated prompt cannot dismiss an approval. Stop and Interrupt close the turn against late tool and approval events. A title-based finish is provisional and an explicit interrupt can correct it. For UUIDv7 turns, a strictly newer timestamp allows an automatic continuation without a prompt. Opaque IDs require an explicit prompt to switch turns. When IDs are missing, event order cannot be verified.

A Codex **Action Required** title puts its live tmux pane in **Needs you** even while the turn is working. When the title clears, the underlying turn state becomes visible again. Answer title-only requests in the terminal. Numbered shortcuts require a request from the hook.

Acknowledgement applies to the current unread result and its identity. Opening a web terminal, reading a snapshot or moving a tab through Automanaged leaves the unread flag set. An explicit **Mark as read**, `pitwall seen`, or a qualifying tmux visit acknowledges the result. A repeated Stop without a turn ID preserves the acknowledged result until new activity is observed. It also preserves an unread failure. A newer result that replaces it keeps its unread flag. A confirmed agent session end follows the normal `gone` lifecycle.

The web **Review** queue shows the latest recorded completion for each live conversation, including after the unread flag clears. **Mark reviewed** records an explicit review of that completion and clears its unread flag if it is still unread. **Mark as read** from the terminal leaves the result in **To review** until it is reviewed. A newer result goes back to **To review**. A stale acknowledgement is rejected even when both completions have the same timestamp. The result and its review timestamp live on the pane.
