"""Validate and maintain the local lane records shared by restore and the hooks."""

import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path


ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_.-]*\Z")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.I)


def fields(line):
    row = line.rstrip("\n").split("\t")
    if len(row) in (9, 10) and all(row[:9]) and ID.fullmatch(row[1]) and row[8].isdigit():
        return row
    return None


def records(directory):
    try:
        paths = list(directory.iterdir())
    except OSError:
        return
    for path in paths:
        if not ID.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            continue
        try:
            with path.open() as stream:
                row = fields(stream.readline())
                info = os.fstat(stream.fileno())
        except (OSError, UnicodeError):
            continue
        if row and row[1] == path.name:
            yield path, row, info


def native_root(harness):
    if harness == "claude":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    if harness == "codex":
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return None


def available(row):
    harness, sid, cwd = row[:3]
    if not Path(cwd).is_dir():
        return False

    root = native_root(harness)
    transcript = Path(row[9]) if len(row) == 10 and row[9].startswith("/") else None
    if root is not None and (UUID.fullmatch(sid) or transcript is not None):
        if transcript is not None and transcript.is_file():
            return True
        try:
            if harness == "claude" and any(root.glob(f"*/{sid}.jsonl")):
                return True
            if harness == "codex" and any((root / "sessions").glob(f"*/*/*/*{sid}.jsonl")):
                return True
            if harness == "codex" and any((root / "archived_sessions").glob(f"*{sid}.jsonl")):
                return True
        except OSError:
            return True
        # A missing or unreadable profile may be a different harness installation.
        if harness == "codex":
            root = root / "sessions"
        return not (
            (root.is_dir() and os.access(root, os.R_OK | os.X_OK))
            or (transcript is not None and transcript.parent.is_dir()
                and os.access(transcript.parent, os.R_OK | os.X_OK))
        )

    if harness == "hermes":
        database = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes") / "state.db"
        if database.is_file():
            try:
                with sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True) as db:
                    return db.execute("SELECT 1 FROM sessions WHERE id = ?", (sid,)).fetchone() is not None
            except sqlite3.Error:
                return True

    return True


def expired(row, active, days, now):
    return days > 0 and row[1] not in active and int(row[8]) <= now - days * 86400


def write_record(path, row):
    fd, temp = tempfile.mkstemp(prefix=".checkpoint-", dir=path.parent, text=True)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write("\t".join(row) + "\n")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def save_bookmark(state, name):
    prior = {row[1]: row for _, row, _ in records(state / "lanes")}
    selected = {}
    for line in sys.stdin:
        if not line.strip():
            continue
        row = fields(line)
        if row is None:
            raise ValueError("a lane has invalid recovery metadata")
        previous = prior.get(row[1], [])
        if row[-1] == "-" and len(previous) == 10:
            row[-1] = previous[9]
        selected.setdefault(row[1], row)
    if not selected:
        raise ValueError("no live conversations to bookmark")
    root = state / "bookmarks"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = root / name
    if destination.exists() or destination.is_symlink():
        raise ValueError("that bookmark already exists")
    with tempfile.TemporaryDirectory(prefix=".bookmark-", dir=root) as staging:
        snapshot = Path(staging) / "snapshot"
        snapshot.mkdir(mode=0o700)
        for sid, row in selected.items():
            write_record(snapshot / sid, row)
        snapshot.rename(destination)
    print(f"Bookmarked {len(selected)} lane(s) as {name}.")


def checkpoint(directory, active, days, now, autosave):
    prior = {row[1]: (path, row, info) for path, row, info in records(directory)}
    saved = pruned = 0
    if autosave:
        for line in sys.stdin:
            row = fields(line)
            if row is None:
                continue
            sid = row[1]
            active.add(sid)
            previous = prior.get(sid, (None, [], None))[1]
            if previous[:8] == row[:8] and previous[9:] == row[9:] and int(previous[8]) > now - 86400:
                continue
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_record(directory / sid, row)
            saved += 1
    for path, row, info in prior.values():
        if expired(row, active, days, now):
            try:
                current = path.lstat()
                if (current.st_ino, current.st_mtime_ns) == (info.st_ino, info.st_mtime_ns):
                    path.unlink()
                    pruned += 1
            except FileNotFoundError:
                continue
    print(saved, pruned)


def main():
    if sys.argv[1] == "bookmark":
        try:
            save_bookmark(Path(sys.argv[2]), sys.argv[3])
        except (OSError, ValueError) as error:
            sys.exit(f"pitwall: {error}")
        return
    operation, path, days, mode = sys.argv[1:]
    directory = Path(path)
    active = set(os.environ.get("PITWALL_RESTORE_ACTIVE", "").splitlines())
    now = int(time.time())
    days = int(days)
    if operation == "checkpoint":
        checkpoint(directory, active, days, now, mode != "off")
        return
    ordered = sorted(records(directory), key=lambda entry: (int(entry[1][8]), entry[2].st_mtime_ns), reverse=True)
    for _, row, _ in ordered:
        if expired(row, active, days, now):
            continue
        usable = row[1] in active or available(row)
        if mode == "status":
            print("\t".join(row[:9] + ["available" if usable else "unavailable"]))
        elif usable and mode != "unavailable" or not usable and mode == "unavailable":
            print("\t".join(row[:9]))


if __name__ == "__main__":
    main()
