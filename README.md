# pitwall

<p align="center">
  <img src="preview/pitwall-dash.png" alt="The Pitwall dashboard with Lanes, Settings and Plugins across the top. On the left are synthetic agent lanes grouped by state. The right pane shows the selected lane’s output." width="820">
</p>

[Watch the dashboard walkthrough (MP4)](preview/pitwall-dashboard.mp4).

<p align="center">
  <a href="https://github.com/mateonunez/pitwall/actions/workflows/main.yml"><img src="https://github.com/mateonunez/pitwall/actions/workflows/main.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/tmux-3.2+-f59e0b.svg" alt="tmux 3.2+">
</p>

Hey there! I'm **pitwall**. You run a few coding agents in tmux, and I keep an eye on all of them for you. Your status line tells you which one is working, which one is waiting for you, and which one finished while you were looking somewhere else. One key lists them all; another takes you straight to the one that needs you.

Your agents tell me what they are doing through a hook. When you enable Automanaged, I check the visible input near the cursor to detect drafts and keep only a draft marker. I touch the network only through a plugin you add, like OpenTimeline's.

> **Status:** pre-1.0, used every day with Claude Code, Codex and Hermes. Things can still change between releases.

On macOS 14 and newer, [Pitwall Island](macos/README.md) brings your tmux workspace to the MacBook notch. Click it to find agent lanes and tabs, see what needs your attention, and check cached usage limits.

## Quick start

You need tmux 3.2 or newer. The installer uses python3 to edit your agents' settings safely.

**1. Add me to tmux.** Put this line next to your other plugins in your tmux config, then press `prefix` + `I` to let [TPM](https://github.com/tmux-plugins/tpm) fetch me:

```tmux
set -g @plugin 'mateonunez/pitwall'
```

**2. Put the `pitwall` command on your PATH:**

```sh
ln -s ~/.tmux/plugins/pitwall/bin/pitwall ~/.local/bin/pitwall   # or anywhere on your PATH
```

**3. Teach your agents to report:**

```sh
pitwall install           # shows what it would add, changes nothing
pitwall install --write   # adds it, with a backup next to each file it touches
```

**4. Restart your agents.** They read hooks when they start. Codex asks you to trust each new hook, and Hermes asks you to approve each one once: say yes.

**5. Check.** `pitwall doctor` lists anything still missing.

Just want a look first? `pitwall demo` starts a throwaway tmux server with a few fake lanes (attach with `tmux -L pitwall-demo attach`), and `pitwall demo stop` removes it.

<details>
<summary>Without TPM</summary>

```sh
git clone https://github.com/mateonunez/pitwall.git
ln -s "$PWD/pitwall" ~/.tmux/plugins/pitwall
ln -s "$PWD/pitwall/bin/pitwall" ~/.local/bin/pitwall
```

Then add `run-shell ~/.tmux/plugins/pitwall/pitwall.tmux` to your tmux config, reload it, and continue from step 3.
</details>

### Open Island on macOS

After setting up Pitwall in tmux, run `pitwall island` from the tmux server you want to use. The first launch builds the native app with Swift 6 or newer. Click the notch to open it. On a display without a notch, click the capsule below the menu bar. [Install, configure and troubleshoot Island](macos/README.md).

## The keys to remember

| Key | Does |
| --- | --- |
| `prefix Space` | **The dashboard**: every lane, workspace and action, in one place |
| `prefix a` | **Jump** to the next lane that needs you; again to cycle |
| `prefix R` | **Restore** the agents a dead tmux took with it |
| `prefix ?` | tmux's own help, which lists these too |

Forgot one? `pitwall keys` prints every key, in tmux and in the dashboard.

## Which agents

| Agent | What you see | What you do |
| --- | --- | --- |
| Claude Code | working, asking, done, gone; subagents included | `pitwall install --write`, restart Claude |
| Codex | working, asking, done, gone | `pitwall install --write`, restart Codex, trust the hooks |
| Hermes | working, asking, done, gone | `pitwall install --write`, restart Hermes, approve the hooks once |
| gemini, qwen, opencode, grok, pi, droid, amp, cursor-agent, copilot, crush, goose, aider, kiro-cli | the lane, at rest (`○`) | nothing; to see more, wire its hooks as below |

For Hermes, the installer adds a `hooks:` block at the end of `~/.hermes/config.yaml` and leaves the rest of the file, comments included, as it was. If your config already has a `hooks:` block, it prints the lines to paste instead.

<details>
<summary>Wiring another agent</summary>

Any agent with hooks can report. Have each hook run `bin/pitwall-hook <Event> <agent>` with a JSON payload on stdin that carries `session_id` and `cwd`:

| Event | Lane becomes |
| --- | --- |
| `SessionStart` | idle |
| `UserPromptSubmit` · `PreToolUse` · `PostToolUse` | working |
| `PermissionRequest` | asking |
| `Stop` | done (or idle, if you are looking at it) |
| Claude's `StopFailure` | ends the turn and marks it as failed |
| Claude's `Notification` with `idle_prompt` | settles a lane still marked working after its turn |
| Codex's `Interrupt` | idle |
| `SessionEnd` | gone |

After a Claude turn, a running subagent or teammate keeps the spinner on. A background monitor or shell can keep running while the lane waits for its next turn.
If Codex omits the final hook, Pitwall can also settle a working lane when the same turn's terminal title drops its activity indicator. Keep `activity` first in Codex's terminal title to use this fallback.

Restore already knows how to resume grok, opencode and pi. For any other agent, tell it how: `set -g @pitwall-resume-mytool 'mytool --resume {id}'`. To recognise more programs as lanes, change `@pitwall-agents`.
</details>

## What you get

- **A status line that says who needs you.**
  - `◆` amber: the agent is asking you something. It turns red after ten minutes.
  - `✓` green: it finished and its result is unread.
  - A spinner while it works, including subagents left running in the background.
  - `○` when it rests, and `✗` when it has gone.

  I slip these into the format your theme already has, so your theme stays yours.
- **The dashboard** (`prefix Space`), one place for everything. Start typing to find a lane, a workspace or an action. A lane that asks can be answered right there with `1` `2` `3`, without leaving the dashboard. The actions you use most are one `ctrl` key away, even while you search: `ctrl-d` the worktree's diff in lumen, `ctrl-o` nvim in its folder, `ctrl-g` lazygit, `ctrl-p` its PR, `ctrl-s` write to the agent, `ctrl-w` move it to a workspace (and `undo` puts it back). `→` lists them all, with reading its whole output, interrupting or restarting the agent, and more. It opens on the lane you were in. Favorites lead the list, followed by lanes waiting for you. An asking lane shows its question on its row (`Allow pnpm release --tag v0.2.0?  1 Yes · 2 Yes, always · 3 No`), the others what their agent is on. Select a few lanes (`ctrl-v`, or type `select idle`) and `ctrl-x` closes them all, `ctrl-w` moves them, `ctrl-s` writes the same message to each.
- **The jump** (`prefix a`) takes you to the next lane that is asking or done.
- **Several agents in one window.** Each pane is its own lane (`ait.1`, `ait.2`), and the window shows the most urgent one.
- **Names that mean something.** A window running Claude Code would show up as `2.1.323`; I name it after the agent's folder instead.
- **Your agents survive a dead tmux.** When the tmux server dies, you see `↺ 4` the next time you start it. `prefix R` opens recoverable lanes in the dashboard. Search by workspace, tab, agent or folder. Press Enter to review the selected lane, then `y` to resume it. The preview shows the saved folder, its current branch when available and when the lane was last saved. `pitwall restore` brings back all recoverable lanes from the CLI. An agent you closed on purpose stays closed. Pitwall updates the recovery records when live tabs change. The picker skips missing folders and sessions that Claude, Codex or Hermes no longer stores. Inactive records expire after 30 days by default. Change the retention or turn layout autosave off in Settings under Agents and workspaces.
- **Workspaces.** A workspace is a tmux session. The dashboard lists them with who waits in each, and moves lanes between them, as does `pitwall move website oss`. With tmux's `renumber-windows` on, moving a window out leaves no gap in the numbers.
- **Context on every lane.** The dashboard's preview shows the model, how full the context is and the tokens used. Your Claude and Codex usage limits sit in the status line with the time left to each reset (`claude 5h 8% ↻4h · wk 34% ↻5d`), read from [CodexBar](https://github.com/steipete/CodexBar). They turn amber at 80%.
- **Lanes as worktrees.** `pitwall new fix-login` creates a worktree with [gwm](https://github.com/kbrdn1/gwm), opens a window there and starts your agent. `pitwall done @3` shows the diff in [lumen](https://github.com/jnsahaj/lumen) and removes the worktree if you confirm.
- **Plugins.** `pitwall plugin add` takes an official plugin by name, a folder of yours, or any GitHub repo. A plugin can bring a dashboard view, a `pitwall` command, a piece of the status line and a reaction to lane events. [OpenTimeline](plugins/opentimeline) is the first: a lane that starts asking shows up in its Needs you, and its stories come back as a dashboard view, each linked to its lane. See [Plugins](#plugins).
- **Made for agents as well.** `pitwall ls` prints one line per lane with a short ref (`@1 lab/opentimeline asking 3m codex Allow pnpm release --tag v0.2.0?`), `--json` for scripts (with each asking lane's question and choices), `pitwall peek @1` shows a lane's last lines, and `pitwall answer @1 1` / `pitwall send @1 "…"` act on one. `pitwall install --write` also links a skill (`skills/pitwall`) into Claude Code, Codex and Hermes, so an orchestrator reads the fleet, reports who waits on you and what they ask, and acts on a lane only after you say yes.

## Settings

Open **Settings** from Lanes with Tab or type `settings`. Choose a category or type to search across settings. Enter opens a preference and shows its current and default values. Esc goes back with the filter and focus intact. In text fields, `ctrl-u` clears and `ctrl-d` inserts the default.

**Settings → Usage** opens the session activity and cost table. Display layout and colours have separate categories. Model prices open in your local editor. Settings saves overrides under `$XDG_CONFIG_HOME/pitwall/settings`, defaulting to `~/.config/pitwall/settings`. Run `pitwall settings` to list scalar preferences.

<img src="preview/pitwall-settings.png" alt="Settings opens with a compact list of categories and a preview of the selected category." width="820">

### Feature Preview · Automanaged

Turn on **Automanaged** in Settings to sort agent tabs, including ones opened later. Pitwall creates **needs-you**, **working**, **monitoring**, **review**, **draft** and **idle**. Each managed workspace appears in the tab strip, workspace list, and workspace cycling while it has a tab. Quiet tabs move through Review and reach Idle after a 15-minute grace period. Terminal redraws leave that deadline in place. Change **Idle timeout (seconds)** in Feature Preview. Enter 0 to move quiet tabs immediately.

An unread result stays unread until its tab has been selected in an attached tmux client for 10 continuous seconds after completion. Switching away resets the timer. **Review acknowledgement (seconds)** sets the interval. To acknowledge immediately, highlight the lane in Lanes and open its actions (`→`), then press `k` for **Mark as read**. Use this for tabs linked to several workspaces or set the interval to 0 for manual acknowledgement only. Acknowledged quiet tabs move to Idle when you leave them.

A split tab uses the highest-priority signal across its panes. A blocking request goes to **Needs you**, then active work goes to **Working**, a background watcher to **Monitoring**, an unread result to **Review**, and unsent input to **Draft**. Quiet tabs fall back to the Idle timeout. In Lanes, search `state:asking` for blocking requests or `state:done` for unread results, wherever their tabs are. Failures use a ✗ and stay in the lane details until the next turn. Pitwall updates watchers from Claude's task snapshot at the end of a turn. Type `monitoring` or `failed` to filter Lanes. With Claude Code 2.1.78 or newer, `pitwall install --write` adds the `StopFailure` hook to an existing setup.

The tab you are using moves after you leave it. Tabs with a shell pane or links to several workspaces stay in place. The project's recipe and restore records keep their workspace of origin. After a tmux restart, restored agent tabs are sorted again while the preview is on. Turning the preview off pauses routing and keeps tabs where they are.

- **Labels** appear in the selected lane's details. In a lane's actions, `l` adds a label and `L` removes one. Labels follow the agent session across moves and restores. Type `label:qa state:asking` to filter lanes or `select label:qa` to mark all matches. Label actions apply to the selection when it exists.
- **Draft** holds quiet tabs with unsent input in a recognized Codex, Claude Code or Hermes prompt. Type normally in the agent. When you leave the tab, Pitwall checks the visible prompt near its cursor and stores only a marker. The draft stays in the agent. Find it under **Drafts** in the dashboard or search `draft`.
- **Workspace tabs.** The Tabs layout, dashboard and workspace cycling use the same priority. The dashboard keeps a workspace summary above the lanes. Type `workspaces` to open the full workspace list. Tabs that are working stay visible while you visit other workspaces. On tmux 3.4 or later with the default status mouse binding, click a pinned tab to open it directly. The stock `prefix (` and `prefix )` shortcuts cycle workspaces. The selected tab and dashboard row use their workspace accent. Set each colour in **Settings → Colours**. The dashboard also shows where a visible tab will move after you leave it.

## A workspace from a small file

`pitwall up` brings a project back in one command: its tabs, agents, dev servers and nvim. Put a `.pitwall.toml` in the repo, or a `<name>.toml` in `~/.config/pitwall/up/`:

```toml
workspace = "lab"            # the tmux session, made if missing

[[tab]]
name  = "ait"
agent = "claude"             # resumes its last session in this folder

[[tab]]
name = "gateway"
run  = "pnpm --filter gateway dev"

[[tab]]
name     = "linear"
agent    = "codex"
worktree = "linear-sync"     # a gwm worktree, made if missing
```

- `pitwall up ait` (or `pitwall up` inside the repo) opens what is missing and keeps what is already there, so running it again after closing a tab brings back only that tab.
- A tab can also have `dir` (relative to the workspace's folder), `fresh = true` (a new agent instead of the last session), and `[[tab.pane]]` for more panes. `[[include]] path = "…"` adds another project's tabs.
- `pitwall up --save lab` writes the recipe from the workspace you have open: each tab's folder, and its agent (with its `session`, so each tab resumes its own conversation) or running command. From then on it stays current by itself: open, close or rename a tab, or start a new agent session, and the recipe follows. If you edit the file by hand, it stays exactly as you left it.
- `--dry` shows what it would do, and `--list` shows the recipes and how much of each is up. In the dashboard, type `up` (or press `ctrl-u`).
- A recipe from a repo runs commands, so the first time, and again after it changes, pitwall asks before running it. Recipes in your own `~/.config` never ask.

## In Neovim

The repo is also a Neovim plugin (`lua/pitwall`). With lazy.nvim:

```lua
{ "mateonunez/pitwall", event = "VeryLazy", config = function() require("pitwall").setup() end,
  keys = { { "<leader>pp", "<cmd>Pitwall<cr>", desc = "pitwall: lanes" } } }
```

- **`:Pitwall` picks a lane.** It uses Telescope when installed, with the lane's screen as the preview. `⏎` takes you to the lane in tmux, `<C-f>` opens its folder in Neovim (a tab-local `cd`, then find files), and `1` `2` `3` answer it when it asks, after a confirm.
- **`:PitwallCd`** moves this tab into a lane's folder, its worktree.
- **`require("pitwall").status()`** returns `◆2 ✓1` for your statusline, refreshed in the background.

## Tabs, if your status line is full

```tmux
set -g @pitwall-layout tabs
set -g @pitwall-system on   # optional: cpu, gpu, memory, disk, network, battery
```

<img src="preview/pitwall-tabs.png" alt="Automanaged tmux tabs with Working expanded alongside the selected Review workspace." width="820">

- **On top: your workspaces, as Chrome-style tab groups.** Each workspace is a pill that counts who waits there and who works (`lab ◆1 ⠙2`), so the numbers of your tabs never move. The one you are in opens into its windows: numbered for `prefix 1`–`9`, joined by an amber underline, with the current one lifted. Tabs shrink to fit, and clicking a pill or a tab takes you there.
- **At the bottom: a thin line with the numbers.** Your usage limits are on the left. With `@pitwall-system on`, the right side shows the machine: cpu, gpu, memory, free disk, network, battery and the clock. A value turns amber only when it needs a look. In a narrow pane it keeps cpu, memory and disk.

The numbers are read every few seconds, only while you are attached, in about 80 ms and without root. The round tab ends need a [Nerd Font](https://www.nerdfonts.com); `set -g @pitwall-tab-caps off` gives plain ends. `set -g @pitwall-layout inline` brings your theme's status line back.

## In the dashboard

It works like a command palette: you type, it finds. Each lane shows what its agent is on, and the preview on the right adds its branch and changes, how full its context is, and what a plugin's view links to it (OpenTimeline's stories).

When results continue offscreen, the line above the shortcuts shows how many are above or below. Scroll with Page Up and Page Down or type to filter the full list.

| Key | Does |
| --- | --- |
| *type* | Find lanes, workspaces, actions, commands and rows that plugins include in the main search. Name an action and a lane, like `rename ait` or `diff website`, and that action comes first, ready for `⏎`. `//rate limit` searches what the lanes printed, on `⏎` |
| `F1` `F2` | Find requests or unread results across workspaces. Each shortcut appears in Lanes when the search is empty and there are matches. Esc clears the filter. |
| `ctrl-j` `ctrl-k` | Down, up on QWERTY. Colemak uses `ctrl-n` / `ctrl-e`. The arrows work in both layouts. |
| `Page Up` `Page Down` | Move by a screen of results, keeping the current search |
| `⏎` | Go to the lane · switch to the workspace · a plugin row's first action · run the action |
| `ctrl` + key | An action on the lane under the cursor, at once, even mid-search: `ctrl-d` the worktree's diff in lumen · `ctrl-o` nvim in its folder · `ctrl-g` lazygit · `ctrl-p` its PR · `ctrl-s` write to the agent · `ctrl-w` move to a workspace · `ctrl-r` rename · `ctrl-v` select (the search stays, to pick several) · `ctrl-t` new gwm worktree · `ctrl-y` copy the resume command · `ctrl-x` close, after a `y` |
| `1` `2` `3` | Answer the lane under the cursor when it asks (with the search empty) |
| `space` | Read the lane's whole output, in `less` (with the search empty) |
| `*` | Add or remove the highlighted lane from Favorites. Use it with an empty search or in the lane's actions (`→`). Favorites appear first in both groupings and among matching lanes in search. The star stays with the tmux pane until you remove it or close the pane. |
| `→` | Show available actions. Move with `j` / `k` on QWERTY or `n` / `e` on Colemak. Use `K` on QWERTY or `k` on Colemak to mark a completion as read. |
| `undo` | Type it: the command that puts the tabs of the last move back |
| `tab` `shift-tab` | Next and previous tab (Lanes, Settings, Plugins) |
| `ctrl-f` | Lanes by workspace, or by state (working, idle, gone), remembered for the next time |
| `esc` or `←` | Back: the actions, then the search, then the selection, then close (`ctrl-c` closes from anywhere) |
| `?` | Open help with an empty search. Press Tab for the state legend, or type `legend` in Lanes to open it directly |

**Usage in Settings.** Your Claude and Codex limits are shown with a bar, the time to each reset, and the week's pace: on pace, or how long it lasts at this rate. Each session gets a row with aligned columns: its agent, model, context used, tokens, the share read from the cache, its cost, turns, and today's time working and waiting on you (amber past ten minutes), with a total for all lanes. On the right, the session under the cursor in detail: tokens by kind, cost in total, per turn and per day, when it started and how long it has run. Cost is the API-list equivalent, from Anthropic's published prices for Claude models (1-hour cache writes included). For other agents add a line to `~/.config/pitwall/prices`, such as `gpt-6.2 <input> <output> <cache-write> <cache-read>` per million tokens; until then they show `—`. With `@pitwall-system on` you also get the machine's cpu and memory over the last two minutes. `pitwall stats --today` prints the same day per lane in a terminal.

Reopening Usage shows the last sample for the same tmux server and day while it reads current metrics in the background. The panel marks a saved sample as `Last seen`.

The Usage detail shows the disk space allocated to the session transcript when Pitwall can read it.

**Plugins.** Choose an integration to open its view. Esc returns to the plugin list after clearing any filter. OpenTimeline's shows the last seven days of stories, grouped by project, with what needs you (a `blocker`) first. On the right are a story's latest updates and the lanes it belongs with: `⏎` opens it in the browser, and `ctrl-g` takes you to its lane. When the server does not answer, the view says so and offers to start it, to ask your agent to bring it up, or to download it.

Selections are careful: they follow lanes as they re-sort, selected lanes the search hides are counted ("1 not shown"), an action always names what it moves ("Move 2 lanes to"), and a move clears the selection. A test drives the real dashboard for each of these.

## Plugins

```sh
pitwall plugin add opentimeline          # an official plugin, by name
pitwall plugin add ~/code/my-plugin      # a folder of yours, linked: edit it and pitwall follows
pitwall plugin add someone/pitwall-thing # a GitHub repo (owner/repo[@ref]), or any git URL
pitwall plugin                           # what is installed, from where, and what each brings
```

A plugin is a folder with a `plugin.toml` and one executable, in any language. pitwall calls it on lane events, for its dashboard view, for its actions and for its `pitwall <command>`. Each call runs in the background, so a plugin never slows the dashboard or an agent's hook. Code from a repo is shown first, and installed or updated only after you say yes. [docs/plugins.md](docs/plugins.md) has the whole contract.

| Plugin | Brings |
| --- | --- |
| [opentimeline](plugins/opentimeline) | Lane states as signals in [OpenTimeline](https://github.com/mateonunez/opentimeline)'s Needs you, its stories as a dashboard view, Needs you's count in the status line, `pitwall ot` |

### Handoffs in OpenTimeline

Post the result, evidence, blockers and next action in the project’s OpenTimeline story and share its link. From **Plugins → OpenTimeline**, use `ctrl-y` on a story to copy the link or Enter to open it. The plugin’s seat can read stories and send lane signals. Write updates in OpenTimeline with your own account.

If you used the former `pitwall handoff` command, your notes are still Markdown files under `$XDG_STATE_HOME/pitwall/handoffs` (default `~/.local/state/pitwall/handoffs`). Open them in an editor and bring any context you still need into the appropriate OpenTimeline story. The old local queue is retired.

## Commands

| Command | Does |
| --- | --- |
| `pitwall ls [--json]` | Every lane, the ones that need you first |
| `pitwall peek @N [lines]` | The last lines of a lane |
| `pitwall go @N` · `pitwall next` | Go to a lane · to the next one that needs you |
| `pitwall ls --workspace NAME --json [--root DIR ...]` | Inspect one exact tmux workspace, optionally limited to directory roots. Scoped rows use pane IDs |
| `pitwall answer @N <1\|2\|3>` · `pitwall send @N <text>` | Answer a lane that asks (never one that works) · write to a lane's agent |
| `pitwall dash` | The dashboard, outside a popup |
| `pitwall stats [@N]` · `--today` | Model, context and tokens per lane · today's time working and waiting on you |
| `pitwall features` | Local feature counts for the last 7 and 30 days and all time, including zeroes |
| `pitwall quota [--refresh]` | Claude and Codex usage limits |
| `pitwall saved` | The agents I can bring back |
| `pitwall restore [--dry\|--all\|--one <session-id>]` | Resume saved lanes. Use `--one` to resume a single recoverable session |
| `pitwall forget <id>` | Drop a saved agent |
| `pitwall ws` | Workspaces; also `new <name> [dir]`, `go`, `rename <old> <new>`, `close <name>` |
| `pitwall up [name] [--dry]` · `--list` · `--save [ws]` | A workspace from its recipe (only what is missing) · the recipes · write one from an open workspace |
| `pitwall move <@N\|window> <workspace>` | Move a lane, agents still running, to a workspace (created if new) |
| `pitwall new <name> [--agent codex]` · `pitwall done @N` | Worktree, window and agent in one go · review and clean up |
| `pitwall plugin [ls]` · `add <name\|folder\|owner/repo>` · `update` · `rm` | The plugins: what is installed · add one · a repo's new commits · remove one |
| `pitwall ot connect <token>` · `pitwall ot bell <token>` | With the OpenTimeline plugin: its signals · its Needs you count in the status line |
| `pitwall install [--write]` | Hooks for Claude Code, Codex and Hermes, and the agents' skill |
| `pitwall doctor` | What is missing |
| `pitwall demo [stop]` | A throwaway server with fake lanes |
| `pitwall keys` | Dashboard and tmux shortcuts |
| `pitwall island [--check\|--restart\|--stop]` | Open or manage the native macOS workspace |

### Feature usage

`pitwall features` ranks recorded use of dashboard and CLI features over UTC calendar days. A zero means no recorded use in that window since tracking began. Explicit plugin visits, actions and CLI commands are counted per plugin. Hooks, automatic refreshes and restored plugin views do not add feature events.

Lanes counts searches started by typing or with F1 and F2, and the time bands for searches that lead to opening a lane. Restore counts requests, resume commands sent, matching SessionStart confirmations from Claude, Codex and Hermes, and launches without a matching confirmation within 45 seconds. A request reserves its session while it starts. If the pane is still a shell at the deadline, its saved record becomes eligible for retry. Recovery also counts unavailable sessions, autosaved records and expired records. Retention applies to inactive records.

Review records the time from completion to automatic acknowledgement in seconds bands and counts acknowledgements using the 10-second setting. Monitoring counts why the last watcher was cleared: a completed task, an updated task snapshot, a timeout or a session change. The logs contain feature IDs only and stay on this machine in `$XDG_STATE_HOME/pitwall/features` (default `~/.local/state/pitwall/features`). Set `PITWALL_FEATURE_USAGE=off` in the CLI environment or `set-environment -g PITWALL_FEATURE_USAGE off` in tmux to stop recording new events. The report still reads previously recorded counts.

## Options

Set these in your tmux config before the plugin line. Preferences saved in Settings take precedence on startup.

Set **Settings → Keyboard shortcuts → Navigation layout** or run `pitwall settings keyboard-layout colemak` to use Colemak in both the dashboard and Island. The same command with `qwerty` restores the default layout.

| Option | Default | Does |
| --- | --- | --- |
| `@pitwall-key-dashboard` · `-next` · `-restore` | `Space` · `a` · `R` | The keys after `prefix` |
| `@pitwall-keyboard-layout` | `qwerty` | Navigation keys in the dashboard and Island. Set to `colemak` for `n` / `e`. |
| `@pitwall-layout` | `inline` | `tabs` for the layout above |
| `@pitwall-system` | `off` | The machine's numbers on the bottom line (tabs layout) |
| `@pitwall-system-interval` | `5` | Seconds between readings |
| `@pitwall-quota` | `on` | Cached usage limits in the status line and Island |
| `@pitwall-codexbar` | the CLI inside CodexBar.app | Path to `CodexBarCLI` |
| `@pitwall-urgent-after` | `600` | Seconds of asking before a lane turns red; `0` turns it off |
| `@pitwall-idle-after` | `900` | Seconds of inactivity before a quiet tab moves to Idle in Automanaged |
| `@pitwall-review-after` | `10` | Continuous seconds on a tab to mark its results as read in Automanaged. `0` means manual acknowledgement |
| `@pitwall-color-draft` | `#1e3a5f` | Accent of the Draft workspace and dashboard section |
| `@pitwall-color-working` | `#1c4d42` | Working workspace accent |
| `@pitwall-color-needs-you` | `#684217` | Needs you workspace accent |
| `@pitwall-color-review` | `#493762` | Review workspace accent |
| `@pitwall-color-monitoring` | `#24475d` | Monitoring workspace accent |
| `@pitwall-color-idle` | `#363e4a` | Idle workspace accent |
| `@pitwall-toast` | `on` | A short message when a lane starts asking (with its question) or finishes |
| `@pitwall-rename` | `on` | Name agent windows after their folder |
| `@pitwall-up-autosave` | `on` | Keep recipes written by `pitwall up --save` current as their workspace changes |
| `@pitwall-restore-autosave` | `on` | Checkpoint current lane layout on tmux changes |
| `@pitwall-restore-retention-days` | `30` | Days to keep inactive recovery records. Set 0 to disable expiry. |
| `@pitwall-agent` | `claude` | The agent `pitwall new` and the dashboard start |
| `@pitwall-agents` | claude, codex, gemini, qwen, opencode, grok, pi and more | Programs that make a pane a lane, as a regex |
| `@pitwall-resume-<agent>` | known for claude, codex, hermes, grok, opencode, pi | How a saved session resumes, `{id}` for its id |
| `@pitwall-color-asking` · `-done` · `-gone` | `#f59e0b` · `#00c758` · `#fb2c36` | Glyph colours |
| `@pitwall-color-strip` · `-tab` · `-pill` | `#111111` · `#2a2a2a` · `#1f1f1f` | Tab strip, current tab, workspace pills |
| `@pitwall-tab-caps` | `on` | Round tab ends (needs a Nerd Font) |
| `@pitwall-tick-interval` | `0.12` | Seconds per spinner frame |

## Something's off?

- **Start with `pitwall doctor`.** It says what is missing and how to fix it.
- **A lane never changes state.** Did you restart the agent after `pitwall install --write`? Codex needs you to trust the new hooks and Hermes to approve them; until then they do not run.
- **An agent is not listed at all.** It may run under a name I do not know: add it to `@pitwall-agents`.
- **The tabs show little boxes.** Your terminal font has no Nerd Font glyphs: install one, or `set -g @pitwall-tab-caps off`.
- **No usage limits.** They come from [CodexBar](https://github.com/steipete/CodexBar), on macOS. Without it, the status line simply leaves them out.
- **Two Hermes sessions in one folder.** I use the session associated with each terminal to tell them apart. If the match is ambiguous, the lanes keep their previous state.

## How it fits together

```mermaid
flowchart LR
  agents(["Claude Code · Codex · Hermes"]) -- hook events --> hook["bin/pitwall-hook<br/>sh, hot path"]
  hook -- "@pitwall_state" --> tmux[("tmux pane options")]
  hook -- "while working" --> tick["bin/pitwall-tick<br/>spinner frames"]
  tick -- "@pitwall_spin" --> tmux
  tmux --> status["status line<br/>formats only"]
  tmux --> dash["bin/pitwall-dash<br/>popup"]
  tmux --> cli["bin/pitwall<br/>ls · peek · next"]
  cli -- snapshot --> island["Pitwall Island<br/>macOS notch"]
  island -- actions --> cli
  tmux -- tabs and usage --> island
  visit(["you visit a lane"]) -- "tmux hook" --> tmux
```

The hook runs next to your agents' other hooks on every tool call, so it stays in plain `sh` and makes two tmux calls when nothing changed. Drawing is tmux format strings reading pane options: no process starts per redraw. Each agent session leaves a small record in `~/.local/state/pitwall/lanes/` so restore knows what to bring back.

Codex can run its hooks from a shared daemon and Hermes from its gateway. I look for the session ID on a pane and, for Hermes, in the terminal's session record before falling back to the session folder. Codex thread titles can distinguish agents in the same folder. If the match is still ambiguous, the lanes keep their previous state. The words I use are in [CONTEXT.md](CONTEXT.md).

## What's next

What comes next, and why, is in [docs/roadmap.md](docs/roadmap.md).

## Develop

`test/run.sh` runs the tmux integration checks on a throwaway server. On macOS, `swift test --package-path macos` runs the native tests and `pitwall island --build-only` builds the app bundle. [AGENTS.md](AGENTS.md) has the rules for changing me.

Releases follow [Conventional Commits](https://www.conventionalcommits.org): release-please keeps a release PR open with the next version and its changelog, and merging it tags the release. `pitwall --version` prints what you run.

## License

MIT
