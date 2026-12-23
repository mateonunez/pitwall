# Context

The words pitwall uses, and only those.

- **Agent session**: a conversation observed by a local runtime. The session inventory identifies each observation by its source and source-local ID. A conversation may appear through more than one source. Use its agent and conversation ID to correlate those observations when both are known.
- **Lane**: one agent in a terminal, usually in one worktree. With tmux, a window can hold several lanes and shows the most urgent one. A tmux lane is named after its window, plus `.N` when that window has several panes. The local PTY host owns one lane per terminal.
- **State**: what a lane is doing now. Exactly one of:
  - `working`: the agent is thinking or running a tool, or a subagent it started in the background still is (a background shell does not count).
  - `asking`: the agent waits for you (permission, a question, a choice).
  - `done`: the agent finished a turn while you were in another window. It stays `done` until you visit the lane: the unread mark.
  - `idle`: finished and already seen, interrupted, or never started.
  - `gone`: the agent exited. A tmux window can have a plain shell; a local PTY is ended.
  - `live`: the local terminal is open and Pitwall has yet to observe an agent event.
- **Question**: what an asking lane asks, read off its screen when it starts asking (`Allow pnpm release?`) with its numbered answers; dropped once it moves on.
- **Urgent**: an `asking` lane that has waited longer than `@pitwall-urgent-after` (ten minutes). Not a state of its own: a mark that clears when the lane moves on.
- **Workspace**: the tmux session that currently contains a tab.
- **Project**: the original workspace of a routed tab, when Pitwall recorded it. It stays stable as the tab moves.
- **Unread result**: a lane in `done`, including a failed turn or a lane with a background watcher. The [lane state contract](docs/lane-state.md) defines which views count it and how it is acknowledged.
- **Automanaged**: the feature preview that automatically moves agent-only windows into shared workspaces according to their most urgent lane.
- **Label**: a tag on an agent session that can be searched and used to select lanes.
- **Draft**: unsent input in a recognized agent prompt. Automanaged moves its tab to the Draft workspace after you leave it.
- **Monitoring**: at least one background watcher in Claude's latest task snapshot. Automanaged groups passive monitoring into a workspace. The lane keeps its unread mark and other state.
- **Failed**: a turn that Claude ended with an API error. It is unread until someone visits the lane and remains visible until a new turn begins.
- **Search**: what you type in the dashboard; every word must appear in a lane, a workspace, an action, a command or a plugin row included in the main search. Words that start an action's name (`rename`, `diff`, `move`) and words that find a lane suggest that action on that lane. With a leading `/`, the text searched in the lanes' recent output.
- **Selection**: a set of lanes, kept as pane ids so it survives re-sorting. Actions apply to it when it is not empty, else to the lane under the cursor, and say which.
- **Favorite**: a lane you starred. It stays at the top of Lanes across state changes, workspace moves and dashboard openings.
- **Dashboard**: the popup on `prefix Space`: one palette for lanes, workspaces, actions and commands. With the search empty, favorites come first, followed by lanes waiting for you and the remaining lanes in their groups.
- **Action**: something you can do with what is under the cursor, listed by `→`, each on one key; the most used also run with `ctrl` + their key, even mid-search.
- **View**: what the dashboard lists. `tab` switches among Lanes, Settings and Plugins. Usage opens from Settings, and an integration opens from Plugins.
- **Plugin**: a folder with a `plugin.toml` and one executable, installed by name (official, in `plugins/`), from a folder, or from a git repo. It may listen to lane events (`lane.state`, `lane.urgent`), bring a view, a `pitwall <command>` and a segment (its piece of the status line, `@pitwall_seg_<name>`). See docs/plugins.md.
- **Story**: an OpenTimeline conversation, a row of the OpenTimeline plugin's view. A plugin's row belongs with a lane when the lane's tab name appears in what the row is about (a story: its project or title).
- **Recipe**: a workspace written down for `pitwall up`: its tabs, and what each runs (an agent, a command, a worktree). In a repo's `.pitwall.toml` or `~/.config/pitwall/up/<name>.toml`.
- **Ref**: the short handle `@1`, `@2`… that `pitwall ls` prints, valid until the next `ls`. Agents act on refs, not on pane ids.
- **Ledger**: one line per lane state change, a file a day under `~/.local/state/pitwall/ledger/`; it tells how long each lane worked and waited on you.
- **Seat**: the OpenTimeline system identity the OpenTimeline plugin reports signals with. It has `read` and `signal` only.
- **Record**: one file per agent session in `~/.local/state/pitwall/lanes/`: its agent, session id, directory, and where it lived (session, window, pane, tmux server). Written by the hook, read by restore.
- **Archive**: inactive conversations available from saved tmux records and ended local PTY lanes. One entry per agent and conversation. Resuming uses the selected record’s terminal backend and checks that the conversation is still inactive.
- **Restorable**: a record whose tmux server is gone. On a live server, a lane without its agent was closed on purpose and stays closed.
- **Hook**: the one `sh` script every harness (Claude Code, Codex, Hermes) calls on every event. It sets state; it never talks to the network.
