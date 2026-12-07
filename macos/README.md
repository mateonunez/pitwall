# Pitwall Island

Pitwall's native macOS companion lives at the notch. On a display without a notch it floats below the menu bar.

The compact island surfaces lanes that need attention first, otherwise showing activity or idle state. Its other side names the provider with the highest current quota usage and shows the percentage. Click to open the workspace. Its palette finds agent lanes and ordinary tmux tabs by name, original project, task, or agent. It puts Pitwall favorites first and shows the selected lane's approval question alongside the cached Claude and Codex limits.

| Key | Action |
| --- | --- |
| Type | Search this view |
| `Control-J` / `Control-K` or arrow keys | Move the selection. Colemak uses `Control-N` / `Control-E`. |
| `Return` | Open the selected pane or tab, or review a saved lane |
| `Command-1`–`4` | All, Needs you, Review, or Recover |
| `Command-Return` | Open the next waiting or unread lane, or confirm the reviewed recovery |
| `Command-R` | Refresh the workspace or reload the recovery list |
| `Escape` | Back out of recovery confirmation, then the search and view, then collapse |

Control-click the island to enable the optional global shortcut `Control-Shift-Space` or quit. Recover reads Pitwall's existing recovery records on demand and resumes a single confirmed lane. Start tmux before resuming.

Island shares Pitwall's navigation setting. Run `pitwall settings keyboard-layout qwerty` or `pitwall settings keyboard-layout colemak`. Island picks it up when you open the workspace or press Command-R.

## Open Island

Island is an optional part of Pitwall for macOS 14 or newer. The first launch builds it from the checkout with Swift 6 or newer. Start tmux with Pitwall loaded to see agent lanes.

```sh
pitwall island
```

The command reuses the app bundle in `macos/.build` until its sources change. Run it again to open the expanded view. Island uses the tmux socket from the initial launch, or the default socket outside tmux. Run `pitwall island --restart` from the intended session to switch sockets. Use `pitwall island --stop` to close it and `pitwall island --check` to check macOS and build requirements.

Navigation uses stable pane or tab IDs on the observed server and requires one attached terminal. The island uses the Pitwall amber palette and OpenMono when installed, with the system monospaced font as a fallback.

The app loads lanes with `pitwall ls --json` on launch, on expansion, and after coalescing change events from the Pitwall ledger. It batches tmux tab metadata and quota reads in one tmux call. Search filters this snapshot locally. Press Command-R after reconnecting to tmux or changing tabs outside Pitwall. If the quota cache is empty, run `pitwall quota --refresh` in the same tmux server and refresh the workspace.

## Local usage counts

`pitwall features` shows Island opens, openings with a search, manual refreshes, pane jumps and recovery requests, including failures. It records only fixed event names in Pitwall's existing local counts. Launch with `PITWALL_FEATURE_USAGE=off pitwall island --restart` or set tmux's `@pitwall-feature-usage` to `off` to disable the counts. A recovery request counts when Pitwall accepts it. The agent's subsequent SessionStart determines confirmation.

```sh
swift test --package-path macos
```

Atoll informed the compact layout, Nibbu the use of the notch's sides for agent state and usage, and NotchDeck the expanded session list. [Atoll](https://github.com/Ebullioscopic/Atoll) · [Nibbu](https://nibbu.online/) · [NotchDeck](https://github.com/MarazziMarco/NotchDeck)

The overlay uses AppKit and SwiftUI on macOS 14 and up.
