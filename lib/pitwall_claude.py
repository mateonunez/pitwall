"""Match a Claude worker to the interactive session displaying its parked job."""

import json
import os
import re
import subprocess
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
        yield worker["sessionId"], owner, *target.groups(), status, updated // 1000


def attached(tty, owner):
    # A suspended interactive process can keep its parked job after a different command takes over.
    if not tty.startswith("/dev/"):
        return False
    try:
        rows = subprocess.check_output(
            ["ps", "-t", tty, "-ww", "-o", "pid=,tpgid=,args="],
            text=True, errors="replace", timeout=1,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    foreground = attachment = None
    for line in rows.splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        pid, group, command, *args = fields
        if pid == str(owner["pid"]):
            foreground = group
        if pid == group and os.path.basename(command) == "claude" and args == ["attach", owner["parkedJobId"]]:
            attachment = pid
    return foreground is not None and foreground == attachment


def main():
    if len(sys.argv) == 2:
        for worker, owner, *details in parked_jobs():
            if worker == sys.argv[1]:
                print(owner["sessionId"], *details)
                return
        return

    # A workspace change can reveal an already-running job whose start hook was missed.
    panes = {}
    for line in sys.stdin:
        fields = line.rstrip("\n").split(maxsplit=6)
        if len(fields) == 7 and fields[4].isdecimal():
            panes[tuple(fields[1:3])] = fields[0], fields[3], int(fields[4]), fields[5], fields[6]
    for worker, owner, window, pane, status, updated in parked_jobs():
        stored, state, since, tty, transcript = panes.get((window, pane), ("", "", 0, "", ""))
        if updated <= since or (status, state) not in {("busy", "idle"), ("busy", "done"), ("idle", "working")}:
            continue
        session = owner["sessionId"]
        if stored == session:
            print(worker)
        elif status == "busy":
            # A temporary session created during handoff has no transcript of its own.
            path = Path(transcript)
            if not path.is_absolute() or path.name != stored + ".jsonl" or path.exists():
                continue
            if path.with_name(session + ".jsonl").is_file() and attached(tty, owner):
                print(worker, f"{session}:{window}:{pane}:{stored}:{since}")


if __name__ == "__main__":
    main()
