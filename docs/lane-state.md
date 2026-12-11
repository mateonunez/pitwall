# Lane state contract

The effective pane state in tmux is the source for `pitwall ls --json`, the dashboard, Island and the mobile service. The lane is identified by its pane within the tmux server. A tab can hold multiple lanes or be linked into more than one workspace.

| Field | Meaning |
| --- | --- |
| CLI `state` | Effective pane state. `done` means the current result is unread. A watcher or failed turn can coexist with that state. |
| Mobile `unread` | True for the same `done` lane, including when its display state is `failed`. |
| CLI `session`, mobile `workspace` | The physical tmux session in this view. The recorded project origin can differ. |
| CLI `origin`, mobile `project` | The recorded home of a routed tab. Mobile uses the current workspace as a fallback for older or untracked tabs. |

The **Unread** filter on web, iPhone and Island and **F2 Unread** in the dashboard select unread lanes in their current scope. They count a linked pane once. In the mobile list, successful results appear under **Unread** and failed results appear under **Needs you**. A tmux workspace pill counts the panes in that physical workspace. Its checkmark counts successful unread results and its cross counts unread failures when Automanaged is on.

Routing moves a whole tab. Blocking requests take priority across panes, followed by foreground work, monitoring, unread results, drafts and idle. Visible tabs and tabs linked into multiple workspaces stay in place. In single-pane managed tabs, Pitwall uses the tracked agent state when tmux reports a shell wrapper. This also keeps an unread result routable after an agent returns to its shell without an end event. After acknowledgement the tab can move to Idle. Ordinary shells and mixed agent and shell tabs stay in their workspace.

Acknowledgement applies to the current unread result and its identity. Opening a web terminal, reading a snapshot or moving a tab through Automanaged leaves the unread flag set. An explicit **Mark as read**, `pitwall seen`, or a qualifying tmux visit acknowledges the result. A newer result that replaces it keeps its unread flag. A confirmed agent session end follows the normal `gone` lifecycle.

The web **Review** queue shows the latest recorded completion for each live conversation, including after the unread flag clears. **Mark reviewed** records an explicit review of that completion and clears its unread flag if it is still unread. **Mark as read** from the terminal leaves the result in **To review** until it is reviewed. A newer result goes back to **To review**. The result and its review timestamp live on the pane.
