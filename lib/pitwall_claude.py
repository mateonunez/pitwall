"""Match a Claude worker to the interactive session displaying its parked job."""

import json
import os
import re
import sys
from pathlib import Path


def sessions():
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    for path in (root / "sessions").glob("[0-9]*.json"):
        try:
            if not path.stem.isdecimal() or path.stat().st_size > 65536:
                continue
            data = json.loads(path.read_bytes())
            pid = int(path.stem)
            if not isinstance(data, dict) or data.get("pid") != pid or pid <= 0:
                continue
            session = data.get("sessionId")
            if not isinstance(session, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", session):
                continue
            os.kill(pid, 0)
        except (OSError, ValueError, OverflowError, RecursionError):
            continue
        yield data


def parked_jobs():
    records = list(sessions())
    for worker in records:
        job = worker.get("jobId")
        if worker.get("kind") != "bg" or not job or worker["sessionId"].split("-")[0] != job:
            continue
        owners = [
            row for row in records
            if row.get("kind") == "interactive" and row.get("parkedJobId") == job
        ]
        if len(owners) != 1 or sum(row.get("kind") == "bg" and row.get("jobId") == job for row in records) != 1:
            continue
        owner = owners[0]
        target = re.search(r":(@[0-9]+)\.(%[0-9]+)\Z", str(owner.get("tmux")))
        if not target or owner.get("status") != "idle":
            continue
        updated = worker.get("statusUpdatedAt")
        status = worker.get("status")
        # Claude reports shell when only a background command remains after the turn.
        if status == "shell":
            status = "idle"
        if status not in ("busy", "idle") or type(updated) is not int:
            status, updated = "unknown", 0
        yield worker["sessionId"], owner["sessionId"], *target.groups(), status, updated // 1000


def main():
    if len(sys.argv) == 2:
        for worker, *owner in parked_jobs():
            if worker == sys.argv[1]:
                print(*owner)
                return
        return

    # A workspace change can reveal an already-running job whose start hook was missed.
    panes = {}
    for line in sys.stdin:
        fields = line.split()
        if len(fields) == 5 and fields[4].isdecimal():
            panes[tuple(fields[:3])] = (fields[3], int(fields[4]))
    for worker, session, window, pane, status, updated in parked_jobs():
        state, since = panes.get((session, window, pane), ("", 0))
        if updated > since and (status, state) in {("busy", "idle"), ("busy", "done"), ("idle", "working")}:
            print(worker)


if __name__ == "__main__":
    main()
