"""Local agent inventory. Keep runtime actions on their owning source."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


# Isolated Python omits the script directory from its import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pitwall_codex import codex_sessions
from pitwall_desktop import desktop_threads
from pitwall_pty import PtyLanes
from pitwall_tmux import read_lanes


def inventory(env, codex_socket=None, pty_state=None):
    sources = {"tmux": "unavailable", "codex-desktop": "unsupported"}
    sessions = []
    try:
        panes = {}
        rows = read_lanes("", (), (), dict(env, PITWALL_FEATURE_USAGE="off"))
        if not isinstance(rows, list):
            raise ValueError("tmux lane list is unavailable")
        for lane in rows:
            if lane["state"] == "gone" or not lane["harness"]:
                continue
            lane_id = f"{lane['server']}/{lane['id']}"
            panes.setdefault(lane_id, {
                "source": "tmux",
                "id": lane_id,
                "agent": lane["harness"],
                "name": lane["window"],
                "conversation": lane["agent_session"] or None,
                "state": lane["display_state"],
                "monitoring": lane["monitoring"],
                "unread": lane["unread"],
            })
        sessions.extend(panes.values())
        sources["tmux"] = "available"
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass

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
    if pty_state is not None:
        sources["local-pty"] = "unavailable"
        try:
            if not Path(pty_state).is_dir():
                raise ValueError("Local terminal state directory is unavailable")
            sessions.extend({
                "source": "local-pty",
                "id": lane["id"],
                "agent": lane["harness"],
                "name": lane["window"],
                "conversation": lane["agent_session"] or None,
                "state": lane["state"],
                "monitoring": False,
                "unread": lane["unread"],
            } for lane in PtyLanes(pty_state).lanes())
            sources["local-pty"] = "available"
        except (OSError, ValueError):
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
