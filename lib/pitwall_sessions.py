"""Local agent inventory. Keep runtime actions on their owning source."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


# Isolated Python omits the script directory from its import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pitwall_archive import native_scope
from pitwall_codex import codex_sessions
from pitwall_desktop import desktop_threads
from pitwall_pty import PtyLanes, visible_lanes
from pitwall_tmux import read_lanes


def local_inventory(pty, scope=None, *, strict=False):
    """Read only the explicitly selected registry. Apply scope before deduplicating."""
    return visible_lanes([row for row in pty.lanes(strict=strict) if scope is None or native_scope(scope, row)])


def terminal_inventory(env, *, scope=None, pty=None):
    """Read independent terminal sources. Only return rows in the selected scope.

    These internal rows carry dispatch identities. Clients must project them to
    their own public fields and revalidate the original target before actions.
    """
    sources = {"tmux": "unavailable"}
    rows = []
    try:
        scopes = (scope.workspace, scope.root, scope.exact_root) if scope is not None else ("", (), ())
        candidates = read_lanes(*scopes, env)
        if not isinstance(candidates, list):
            raise ValueError("tmux lane list is unavailable")
        panes = {}
        for lane in candidates:
            if lane["state"] == "gone":
                continue
            required = ("server", "id", "window", "harness", "agent_session", "display_state", "monitoring", "unread")
            if not all(key in lane for key in required):
                raise ValueError("Incomplete tmux inventory")
            # A linked pane may have several workspace names. Select only after scope filtering.
            key = lane["server"], lane["id"]
            panes.setdefault(key, lane)
        rows.extend(panes.values())
        sources["tmux"] = "available"
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    if pty is not None:
        sources["local-pty"] = "unavailable"
        try:
            rows.extend(local_inventory(pty, scope))
            sources["local-pty"] = "available"
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return sources, rows


def inventory(env, codex_socket=None, pty_state=None):
    pty = None
    if pty_state is not None:
        try:
            if Path(pty_state).is_dir():
                pty = PtyLanes(pty_state)
        except (OSError, ValueError):
            pass
    sources, rows = terminal_inventory(dict(env, PITWALL_FEATURE_USAGE="off"), pty=pty)
    if pty_state is not None and pty is None:
        sources["local-pty"] = "unavailable"
    sessions = []
    for lane in rows:
        # Terminal previews may be available before a harness is identified.
        # The agent inventory only lists observations with a known harness.
        if not lane["harness"]:
            continue
        native = lane.get("backend") == "pty"
        sessions.append({
            "source": "local-pty" if native else "tmux",
            "id": lane["id"] if native else f"{lane['server']}/{lane['id']}",
            "agent": lane["harness"],
            "name": lane["window"],
            "conversation": lane["agent_session"] or None,
            "state": lane["display_state"],
            "monitoring": lane["monitoring"],
            "unread": lane["unread"],
        })

    sources["codex-desktop"] = "unsupported"
    if sys.platform == "darwin":
        sources["codex-desktop"] = "unavailable"
        try:
            home = Path(env.get("CODEX_HOME") or Path.home() / ".codex").resolve()
            sessions.extend({
                "source": "codex-desktop",
                "id": thread["id"],
                "agent": "codex",
                "name": thread["title"],
                "conversation": thread["id"],
                "state": None,
            } for thread in desktop_threads(home))
            sources["codex-desktop"] = "available"
        except (OSError, subprocess.SubprocessError, RuntimeError):
            pass
    if codex_socket is not None:
        sources["codex-app-server"] = "unavailable"
        try:
            sessions.extend(session for session, _ in codex_sessions(codex_socket))
            sources["codex-app-server"] = "available"
        except (ImportError, OSError, ValueError):
            pass
    return {"sources": sources, "sessions": sessions}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pitwall sessions")
    parser.add_argument("--json", action="store_true", help="print the inventory as JSON")
    parser.add_argument("--codex-socket", help="read live sessions from this local Codex App Server socket")
    parser.add_argument("--pty-state", help="read local Codex terminals from this private state directory")
    args = parser.parse_args(argv)
    if args.codex_socket is not None and not Path(args.codex_socket).is_absolute():
        parser.error("--codex-socket requires an absolute path.")
    if args.pty_state is not None and not Path(args.pty_state).is_absolute():
        parser.error("--pty-state requires an absolute path.")
    snapshot = inventory(os.environ, args.codex_socket, args.pty_state)
    if args.json:
        print(json.dumps(snapshot))
    else:
        for session in snapshot["sessions"]:
            name = session["name"] or session["id"]
            label = "".join(char for char in name if char.isprintable())
            agent = "".join(char for char in session["agent"] if char.isprintable())
            print(f"{session['source']:14} {agent:9} {session['state'] or '—':8} {label}")
        if not snapshot["sessions"] and "available" in snapshot["sources"].values():
            print("No agent sessions found.")
        for source, status in snapshot["sources"].items():
            if status == "unavailable":
                print(f"pitwall: {source} inventory unavailable.", file=sys.stderr)


if __name__ == "__main__":
    main()
