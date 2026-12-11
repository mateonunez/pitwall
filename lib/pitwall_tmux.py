"""Read the tmux source through Pitwall's existing lane contract."""

import json
from pathlib import Path
import subprocess


PITWALL = Path(__file__).resolve().parents[1] / "bin/pitwall"


def read_lanes(workspace, roots, exact_roots, env):
    args = [str(PITWALL), "ls", "--json", "--agent-session"]
    if workspace:
        args.extend(("--workspace", workspace))
    for root in roots:
        args.extend(("--root", root))
    for root in exact_roots:
        args.extend(("--exact-root", root))
    result = subprocess.run(
        args, env=dict(env, PITWALL_LS_PINNED_ROOTS="1"), stdin=subprocess.DEVNULL,
        capture_output=True, check=True, timeout=3, encoding="utf-8", errors="replace",
    )
    return json.loads(result.stdout)


def lane_state(row):
    state = row["state"]
    if state == "done" and row.get("failed"):
        return "failed"
    if row.get("draft"):
        return "draft"
    if state == "idle" and row.get("monitoring"):
        return "monitoring"
    return state
