"""Opt-in local Codex lanes. The PTY host owns the process and screen independently of HTTP."""

import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import tempfile
import subprocess
from fcntl import flock, LOCK_EX
from threading import Thread
import time


TARGET = re.compile(r"pty-[0-9a-f]{32}")
SESSION = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
MAX_ACTIVE = 8
START_GRACE = 12
PROMPT_LIMIT = 4096


SCREEN_ESCAPE = re.compile(r"\x1b\[[0-9;:]*[ABCDEFGHJKXdfm]|[\r\x08]")
ESCAPES = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x09\x0b-\x1f\x7f-\x9f]")


def safe_screen(screen):
    # Allow rendering controls only. Never relay device queries or clipboard commands.
    return ESCAPES.sub(lambda match: match[0] if SCREEN_ESCAPE.fullmatch(match[0]) else "", screen)


def visible_lanes(rows):
    # A launcher can exit after reserving a request but before its host writes the first status.
    originals = {(row["id"], row["agent_session"]) for row in rows}
    rows = [row for row in rows if not row.get("interrupted") or
            (row.get("previous"), row.get("resume")) not in originals]
    replaced = {(row["previous"], row["resume"]) for row in rows
                if row.get("previous") and row.get("resume") and row["resume"] == row["agent_session"]}
    return [row for row in rows if row["pane_pid"] or (row["id"], row["agent_session"]) not in replaced]


def read_record(path):
    with path.open("rb") as source:
        payload = source.read(16385)
    if len(payload) > 16384:
        raise ValueError("Invalid local terminal record")
    record = json.loads(payload)
    if not isinstance(record, dict):
        raise ValueError("Invalid local terminal record")
    return record


def rpc(path, operation, **payload):
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(1.0)
        connection.connect(str(path))
        connection.sendall(json.dumps({"op": operation, **payload}, ensure_ascii=False).encode() + b"\n")
        with connection.makefile("rb") as source:
            response = source.readline(2 * 1024 * 1024)
    if not response.endswith(b"\n"):
        raise ValueError("Local terminal response incomplete")
    message = json.loads(response)
    if not message.get("ok"):
        raise ValueError("Local terminal action is no longer available")
    return message["data"]


class PtyLanes:
    def __init__(self, directory, host=None):
        self.directory = Path(directory).resolve()
        self.host = host
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Local terminal state must be a private directory owned by this user.")
        if len(os.fsencode(self.directory / ("0" * 32 + "/tty"))) > 100:
            raise ValueError("Choose a shorter local terminal state path.")

    def path(self, target):
        if not TARGET.fullmatch(target):
            raise ValueError("Invalid local terminal")
        return self.directory / target[4:]

    def agent(self, env):
        search = os.pathsep.join(path for path in env.get("PATH", "").split(os.pathsep) if os.path.isabs(path))
        return shutil.which("codex", path=search) if search and self.host and shutil.which(str(self.host), path=search) else None

    def row(self, target):
        path = self.path(target)
        record = read_record(path / "lane.json")
        # Reject a partial record here so every reader can isolate just this lane.
        if (type(record.get("created")) is not int
                or any(not isinstance(record.get(key), str) for key in ("window", "session", "folder"))
                or not os.path.isabs(record["folder"]) or "\x00" in record["folder"]
                or not isinstance(record.get("resume", ""), str)
                or (record.get("previous") is not None and not isinstance(record["previous"], str))):
            raise ValueError("Invalid local terminal metadata")
        record.setdefault("origin", None)
        try:
            status = read_record(path / "status.json")
        except FileNotFoundError:
            status = {}
        # A terminated process can leave its last status and socket on disk after an unclean shutdown.
        alive = False
        if status and not status.get("exited"):
            try:
                alive = stat.S_ISSOCK((path / "tty").lstat().st_mode)
                if alive:
                    status = rpc(path / "tty", "status")
            except (FileNotFoundError, ConnectionRefusedError):
                alive = False
        starting = not status and time.time() - record["created"] < START_GRACE
        if alive:
            state = status["state"]
        else:
            state = "live" if starting else "gone"
        unread = alive and status.get("unread", False)
        session = status.get("session") or record.get("resume") or ""
        if not isinstance(session, str) or type(status.get("since", record["created"])) is not int:
            raise ValueError("Invalid local terminal status")
        return dict(record, id=target, backend="pty", harness="codex", pane_pid=alive,
                    agent_session=session if SESSION.fullmatch(session) else "",
                    state=state, display_state=state, since=status.get("since", record["created"]),
                    monitoring=False, urgent=state == "asking" and time.time() - status["since"] >= 600,
                    favorite=status.get("favorite", False), unread=unread, question=None,
                    request=status.get("request"), review=status.get("result") if unread else None,
                    result=status.get("result") if alive else None, result_reviewed_at=status.get("reviewed_at"),
                    starting=starting, interrupted=not status and not starting)

    def lanes(self, *, strict=False):
        rows = []
        for path in self.directory.iterdir():
            if not re.fullmatch(r"[a-f0-9]{32}", path.name) or path.is_symlink():
                continue
            try:
                rows.append(self.row(f"pty-{path.name}"))
            except (FileNotFoundError, json.JSONDecodeError):
                # Older launchers wrote lane.json in place before exec. Never skip a possible live host.
                if strict and ((path / "status.json").exists() or (path / "tty").exists()):
                    raise
            except (OSError, ValueError, KeyError):
                if strict:
                    raise
        return rows

    def action(self, row, operation, **payload):
        if not row["pane_pid"]:
            raise ValueError("Local terminal has ended")
        return rpc(self.path(row["id"]) / "tty", operation, session=row["agent_session"], **payload)

    def start(self, details, folder, executable, request, env, *, previous=None, prompt=""):
        if not self.host or not executable or Path(folder).resolve(strict=True) != Path(folder):
            raise ValueError("Local terminal or project is unavailable")
        target = "pty-" + request.replace("-", "")
        directory = self.path(target)
        with os.fdopen(os.open(self.directory / "launch.lock", os.O_CREAT | os.O_RDWR, 0o600), "r+b") as owner:
            flock(owner, LOCK_EX)
            if directory.exists():
                # Never run the executable twice for one receipt, even after the receipt cache rotates.
                raise ValueError("Local terminal start was already requested")
            lanes = self.lanes(strict=True)
            active = [lane for lane in lanes if lane["pane_pid"] or lane["starting"]]
            if len(active) >= MAX_ACTIVE:
                raise ValueError("Too many active local terminals")
            resume = previous["agent_session"] if previous else ""
            if previous and (not resume or previous not in visible_lanes(lanes)
                             or any(resume in (lane["agent_session"], lane.get("resume")) for lane in active)):
                raise ValueError("This conversation is unavailable or already open")
            record = {"created": int(time.time()), "window": details["name"], "session": details["workspace"],
                      "origin": None, "folder": folder, "resume": resume, "previous": previous["id"] if previous else None}
            with tempfile.TemporaryDirectory(dir=self.directory) as staging:
                pending = Path(staging)
                (pending / "lane.json").write_text(json.dumps(record), encoding="utf-8")
                pending.rename(directory)
                try:
                    proc = subprocess.Popen(
                        [str(self.host), "serve", str(directory / "tty"), str(directory / "status.json"),
                         executable, folder, resume],
                        env=env, stdin=subprocess.PIPE if prompt else subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except OSError:
                    # Only a failed exec is safe to roll back. After dispatch keep the receipt.
                    directory.rename(pending)
                    raise
            Thread(target=proc.wait, daemon=True).start()
            if proc.stdin is not None:
                # The host receives one complete value before starting Codex. Keep it out of the registry.
                with proc.stdin as launch_input:
                    launch_input.write(json.dumps(prompt, ensure_ascii=False).encode("utf-8"))
            return target
