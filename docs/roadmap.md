# Roadmap

Where pitwall goes next, and the rules it keeps on the way.

## The rules

1. **One job.** See and steer coding agents. Worktrees, diffs and publishing use their existing tools. tmux owns terminal sessions and its local interface.
2. **Free when nothing moves.** Agents report transitions. The tmux status bar renders its cached pane options. Any persistent observer must earn its idle cost on a real integration.
3. **Agents read it too.** Every view a person gets has a text form an agent can read in one call, with refs it can act on.
4. **Your setup stays yours.** pitwall slips into the theme, the keys and the shell you already have. Colemak and vim navigation are first-class, not an afterthought.
5. **Nothing risky by default.** pitwall never types into an agent's pane. Anything that would ships off and marked as an experiment.

## Shipped

- **Restore.** The hook keeps one record per agent session. After tmux dies, `prefix R` opens recoverable lanes in the dashboard and resumes the one you choose. `pitwall restore` brings them all back.
- **Lanes as worktrees.** `pitwall new` and `pitwall done`, on [gwm](https://github.com/kbrdn1/gwm) and [lumen](https://github.com/jnsahaj/lumen).
- **Needs you, beyond the terminal.** `lane.state` signals to [OpenTimeline](https://github.com/mateonunez/opentimeline) through a system seat, with the lane's metrics; the credential renews itself.
- **The dashboard** (`prefix Space`): one palette for lanes, workspaces, actions and commands, replacing the board, the workspace picker and the menu. Move, move and go, rename tabs and workspaces, select, new lane or gwm worktree, diff in lumen, close.
- **The dashboard, second round.** Answer an asking lane with `1` `2` `3`; each lane's task under it; branch, changes and a context bar in the preview; read the whole output, write to the agent, the worktree's or the branch's diff, nvim, lazygit, the PR, interrupt, restart, copy the resume command, undo a move, the most used on `ctrl` keys that work mid-search. An OpenTimeline view (`tab`): stories by project, linked to their lanes, and a way out when the server is down.
- **Questions and selections.** An asking lane's question on its row and in its toast; close, interrupt, restart, write to or rename a whole selection (`select idle` picks them).
- **Workspace recipes.** `pitwall up` brings a workspace back from a small TOML file (tabs, agents resumed, servers, nvim, gwm worktrees), only what is missing; `--save` writes one from an open workspace; `up` in the dashboard.
- **A skill for agents.** `skills/pitwall/SKILL.md`, linked by `pitwall install`: an orchestrator reads `ls --json` (questions included) and `peek`, reports like a pit wall, and acts with `answer` / `send` only after a yes.
- **Usage.** A third dashboard view: limits with bars, resets and the week's pace; today per lane (working, waited on you, tokens) from a local ledger the hook keeps; cpu and memory sparklines. `pitwall stats --today`.
- **Lanes in Neovim.** The repo is a Neovim plugin: `:Pitwall` picks a lane (Telescope, its screen as preview; go, open its folder, answer), `:PitwallCd`, and a statusline count.
- **Recipes that keep up.** A recipe written by `--save` follows its workspace (tabs opened, closed, renamed, new agent sessions) until edited by hand.
- **The board as a manager** (now inside the dashboard). Filter (`/`), output search (`//`), workspace scope (`w`), views by state, by workspace or one row per workspace (`g`), sort (`s`), help (`?`), and a selection with tested rules (`v`, `V`, `m`).
- **Workspaces.** tmux sessions as workspaces, managed from the dashboard, `pitwall move`, other workspaces that need you in the status line.
- **Urgent after a while, and the bell.** A lane asking for ten minutes turns red and is sent as `urgent`; Needs you's count can sit in the status line.
- **Tabs.** `@pitwall-layout tabs`: workspaces as Chrome-style tab groups on top, the usage limits and the machine (cpu, gpu, memory, disk, network, battery) on the panes' bottom rule.
- **Signals that reach their lane.** Hooks run outside tmux (Codex's shared daemon, some Claude sessions) find their pane by session, directory or Codex thread name; a lane whose subagents still work in the background stays working.
- **Context on every lane.** Model, context and tokens from each agent's transcript; [CodexBar](https://github.com/steipete/CodexBar) usage limits in the status line.

- **Plugins.** `pitwall plugin add` takes an official plugin by name, a local folder or any git repo (shown, then installed after a yes). A plugin is one executable and a manifest: lane events, a dashboard view, a `pitwall` command, a piece of the status line ([docs/plugins.md](plugins.md)). OpenTimeline moved out of core to become the first, unchanged for its users.

## Core migration

Follow the [working migration plan](core-migration.md) for current coverage, delivery order, verification and rollback. The original phases below explain the scope of each pilot.

The [core contract](core-contract.md) and [target diagram](core-architecture.svg) describe the destination. Each phase has an acceptance check and updates the surfaces it ships.

| Phase | Change | Acceptance and documentation |
| --- | --- | --- |
| **0 · Inventory contract** | Share the tmux display-state mapping between the CLI inventory and web. Keep compatibility reads and the Desktop presence experiment. | Verify duplicate panes, failed sources and unknown Desktop state. Publish the target diagram alongside the current architecture. |
| **1 · Lifecycle outside tmux** | Follow one Codex session launched outside tmux through start, wait when observable, completion and reconnect. Keep scoped web exposure read-only for the pilot. Use the same session and turn identity in the CLI and web. | Run with the tmux socket absent. Test duplicate and late updates, source loss and reconciliation. Record the first CLI and web screenshots with a synthetic project. Decide whether this slice needs a persistent executable before extending its implementation. |
| **2 · Shared views and review** | Migrate the web and iPhone workspace to the common read contract, then Island and the tmux dashboard. Reuse the current transport and preserve exact result acknowledgements. | Compare state, counts and review behavior across clients. Refresh README, Island and iPhone instructions alongside synthetic desktop, iPhone and notch captures. |
| **3 · Actions and recovery** | Put capability checks and target validation behind the common contract. Move terminal control, bookmarks and restore one action at a time through the existing tmux and native adapters. | Verify pane reuse, stale requests, uncertain input and older bookmarks. Capture a synthetic session moving from request to review and recovery. |
| **4 · Alternative terminal backend** | Evaluate one backend that can host and reattach an interactive terminal. Keep the core and its fixtures common. | Prove detached execution, reattach with output and input, resize, cleanup, and acceptable idle cost. Update installation docs and screenshots if the backend ships. |

Keep sample projects and captured data synthetic. Update the current architecture diagram when a change reaches the supported runtime. Use the target diagram for the migration design.

### Review in one draft PR

The draft starts with the inventory contract. Each MVP leaves a usable slice and records its acceptance separately in that same PR.

| Checkpoint | Evidence for ACK |
| --- | --- |
| **MVP 0 · Inventory and compatibility** | Portable state fixtures, the existing CLI and web integration suite, and the published architecture and contract. |
| **MVP 1 · Independent Codex lifecycle** | A real session outside tmux, the same conversation and state in CLI and scoped web, recovery after source loss, and synthetic captures. Record the runtime and language decision here. |
| **MVP 2 · Readers and review** | Matching state and counts across web, iPhone, Island and tmux. Verify a stale acknowledgement leaves the newer result unread. Refresh the corresponding docs and captures. |
| **MVP 3 · Safe actions and recovery** | Reused-pane, expired-approval, uncertain-input and older-bookmark checks. Report the exact paths exercised and record any device acceptance still pending. |
| **MVP 4 · Alternative terminal backend** | Launch one local PTY lane alongside tmux, keep the same conversation across a web restart, and exercise isolation, mobile input and exact resume after the host exits. |

MVP 1 uses the running Codex App Server and the existing web request and stream lifecycle. The synthetic runtime check covers Working, Waiting, Idle, scope and socket recovery. Its [CLI capture](../preview/pitwall-codex-native-cli.png) and [mobile web capture](../preview/pitwall-codex-native-web.png) show the waiting state with tmux absent. The process-ownership decision stays at the terminal-backend checkpoint.

MVP 2 makes the tmux read boundary the source of display state, unread and monitoring for all four workspace views. The web and iPhone Unread filter puts the same results under one count. The review queue still uses the completion identity and its separate acknowledgement. Synthetic captures show the [desktop workspace](../preview/pitwall-shared-state-desktop.png), [mobile web Unread](../preview/pitwall-shared-state-mobile.png) and [Island Unread](../preview/pitwall-shared-state-island.png).

MVP 3 guards terminal and recovery actions against a pane whose conversation or pending request has changed. Local acceptance runs against a separate tmux server with synthetic lanes. The existing receipt store and bookmark formats remain readable across restarts. The [synthetic terminal capture](../preview/pitwall-request-changed.png) shows a new request taking the previous control session back to read-only.

See the [local PTY trial](core-contract.md#local-pty-trial) for the opt-in backend.

Keep the Notables and checkpoint evidence in the PR description. Each ACK identifies the tested commit, commands or CI run, result and remaining limits. Record runtime or device evidence separately from CI. Evaluate the alternative terminal backend after the shared contract has been proven on the current one.

## Other work

| Step | Ships | Done when |
| --- | --- | --- |
| **Spotify, the second plugin** | What plays, from a repo of its own: proves a plugin from outside the tree | `pitwall plugin add mateonunez/pitwall-spotify` and it plays |
| **Workspaces, fuller** | A working directory and a note per workspace; close from the picker | A workspace is a place, not just a name |

## Open questions

- OpenTimeline scopes only agent credentials, so the bell reads Needs you with a person's full token. A `read` scope for people's tokens would let it hold far less.

- Should a lane that has been `asking` for a long time escalate in tmux too, for example with a bell?
- Would a TypeScript CLI earn its keep once `new`, `done` and `restore` arrive, with the hot path staying in `sh`?
