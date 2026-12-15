# Pitwall Island

Pitwall's native macOS companion lives at the MacBook notch. On a display without a notch, it floats below the menu bar.

The compact island shows how many lanes need attention, how many are active, or whether the workspace is idle. The other side shows the highest current usage percentage and its provider. Click to open the workspace. Search finds agent lanes and ordinary tmux tabs by name, original project, task or agent. The workspace puts Pitwall favorites first and shows the selected lane's approval question alongside cached Claude and Codex limits. **Needs you** includes requests and unread failures. **Unread** also includes results whose watcher is still running.

## Open Island

Island is an optional part of Pitwall for macOS 14 or newer. Follow the [Pitwall quick start](../README.md#quick-start) to load Pitwall in tmux. The first launch builds the app in the checkout with Swift 6 or newer. Run this from the tmux server you want Island to use.

```sh
pitwall island --check
pitwall island
```

Run `pitwall island` again to open the workspace. Outside tmux, the first launch uses the default tmux socket. To pick a different server, run `pitwall island --restart` from inside that server. Use `pitwall island --stop` to quit.

## Navigate the workspace

| Key | Action |
| --- | --- |
| Type | Search this view |
| `Control-J` / `Control-K` or arrow keys | Move the selection. Colemak uses `Control-N` / `Control-E`. |
| `Return` | Open the highlighted pane or tab from the search field or results, or review a saved lane |
| `Tab` / `Shift-Tab` | Move between controls. The results list has one Tab stop. In recovery confirmation, Tab moves between Cancel and Resume when Resume is available. |
| `Space` | Activate the focused button |
| `Command-1`–`5` | All, Needs you, Unread, Recover, or Archive |
| `Command-Return` | Open the next waiting or unread lane when Next is available, or confirm the reviewed recovery |
| `Command-R` | Refresh the workspace or reload the recovery list |
| `Escape` | Back out of recovery confirmation, then the search and view, then collapse |

Open **Pitwall options** in the workspace or Control-click the compact island to enable `Control-Shift-Space` as a global shortcut or quit. To open the options from the keyboard, Tab to the menu and press Space. Island shares Pitwall's navigation setting. Run `pitwall settings keyboard-layout colemak` for Colemak or use `qwerty` for the default. Island picks up this setting when you open the workspace or press Command-R.

## Troubleshoot

- **Lanes are unavailable.** Start tmux, load Pitwall and press Command-R. Island reads the socket selected at launch.
- **A pane or tab will not open.** Island needs exactly one attached interactive terminal on that tmux server to choose where to jump. With several terminals attached, open the lane from Pitwall's tmux dashboard.
- **Recover shows a saved lane.** Select it to review the lane, then choose Resume or press Command-Return. Start tmux before resuming. Pitwall confirms recovery when the agent reports its next SessionStart.
- **Archive includes older and deliberately closed agents.** Use the last saved date to distinguish sessions with the same name. Resuming from Archive opens a new tab in the saved workspace.
- **Usage limits are missing.** Pitwall uses [CodexBar](https://github.com/steipete/CodexBar) to populate its cache. With CodexBar installed and quota enabled, run `pitwall quota --refresh` in the same tmux server.

## How it works

The app loads lanes with `pitwall ls --json` and reads tmux tabs and cached quotas in one tmux call. It refreshes on launch, on expansion, and after coalescing local events from Pitwall's ledger and quota updates. Search filters the snapshot in memory. Press Command-R after reconnecting to tmux or changing tabs outside Pitwall. Island opens and resumes items through Pitwall against the observed tmux server.

## Local usage counts

`pitwall features` shows Island opens, openings with a search, manual refreshes, pane jumps and recovery requests, including failures. It records only fixed event names in Pitwall's existing local counts. Launch with `PITWALL_FEATURE_USAGE=off pitwall island --restart` or set tmux's `@pitwall-feature-usage` to `off` to disable the counts. A recovery request counts when Pitwall accepts it. The agent's subsequent SessionStart determines confirmation.

## Develop

Island uses AppKit and SwiftUI, with OpenMono when installed and the system monospaced font otherwise.

```sh
swift test --package-path macos
bin/pitwall island --build-only
```

Atoll informed the compact layout, Nibbu the use of the notch's sides for agent state and usage, and NotchDeck the expanded session list. [Atoll](https://github.com/Ebullioscopic/Atoll) · [Nibbu](https://nibbu.online/) · [NotchDeck](https://github.com/MarazziMarco/NotchDeck)
