"""Saved conversations and guarded resume across terminal backends."""

import argparse
from dataclasses import dataclass
from fcntl import flock, LOCK_EX
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pitwall_pty import PtyLanes, visible_lanes


PITWALL = Path(__file__).resolve().parents[1] / "bin/pitwall"
SERVER_ID = re.compile(r"[0-9]{1,20}:[0-9]{1,20}")
SELECTION_ID = re.compile(r"[a-f0-9]{64}")
ACTIVE_TMUX = "#{?pane_dead,0,#{||:#{@pitwall_resume_pending},#{!=:#{E:@pitwall-state-fmt},gone}}}"


def recovery_key(agent, session):
    return hashlib.sha256(f"{agent}\n{session}".encode()).hexdigest()


def in_recovery_scope(args, workspace, folder):
    if args.workspace and workspace != args.workspace:
        return False
    return (not (args.root or args.exact_root) or folder in args.exact_root
            or any(Path(folder).is_relative_to(root) for root in args.root))


def native_scope(args, row):
    folder = Path(row["folder"])
    try:
        return folder.resolve(strict=True) == folder and folder.is_dir() and in_recovery_scope(args, row["session"], str(folder))
    except (OSError, RuntimeError):
        return False


def command(argv, env):
    return subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, check=True,
                          timeout=5, encoding="utf-8", errors="replace").stdout


@dataclass(frozen=True)
class SavedLane:
    backend: str
    agent: str
    session: str
    name: str
    workspace: str
    folder: str
    updated_at: int
    record: str
    server: str = ""
    available: bool = True

    @property
    def conversation(self):
        return recovery_key(self.agent, self.session)

    @classmethod
    def local(cls, row, available=True):
        return cls("pty", row["harness"], row["agent_session"], row["window"], row["session"],
                   row["folder"], row["since"], row["id"], available=available)

    def selection(self, key=""):
        value = (f"{self.server}\n{self.record}" if self.backend == "tmux" else json.dumps([
            "pty", self.record, self.conversation, self.name, self.workspace, self.folder, self.updated_at,
        ])).encode()
        return hmac.new(key.encode(), value, hashlib.sha256).hexdigest()

    def public(self, key="", *, include_folder=False):
        entry = {"id": self.selection(key), "receiptKey": self.conversation, "agent": self.agent[:30],
                 "name": self.name[:100], "workspace": self.workspace[:100], "updatedAt": self.updated_at,
                 "backend": self.backend, "available": self.available}
        if include_folder:
            entry["folder"] = self.folder
        return entry


class RecoveryArchive:
    def __init__(self, args, env):
        self.args = args
        self.env = env
        self.pty = getattr(args, "pty", None)

    def tmux_server(self):
        try:
            server = command(["tmux", "display-message", "-p", "#{pid}:#{start_time}"], self.env).strip()
        except (OSError, subprocess.SubprocessError):
            return ""
        if not SERVER_ID.fullmatch(server):
            raise ValueError("Invalid tmux server")
        return server

    def tmux_lanes(self, server):
        flags = ["--server", server] if server else []
        plans = command([str(PITWALL), "restore", "--list", "--all", *flags], self.env)
        for record in plans.splitlines():
            fields = record.split("\t")
            if len(fields) != 9:
                continue
            agent, session, folder, workspace, _, name, _, _, updated = fields
            if not updated.isdigit() or not in_recovery_scope(self.args, workspace, folder):
                continue
            if (self.args.root or self.args.exact_root) and not native_scope(
                    self.args, {"folder": folder, "session": workspace}):
                continue
            yield SavedLane("tmux", agent, session, name, workspace, folder, int(updated), record, server,
                            available=bool(server))

    def active_tmux_conversations(self, server):
        if not server:
            return set()
        fields = "#{@pitwall_harness}\t#{@pitwall_session}\t#{@pitwall_resume_pending}"
        rows = command(["tmux", "list-panes", "-a", "-f", ACTIVE_TMUX, "-F", fields], self.env)
        result = set()
        for line in rows.splitlines():
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            agent, session, pending = parts
            if session:
                result.add(recovery_key(pending.partition(":")[0] if pending else agent, session))
        return result

    def entries(self, *, expected_server=None):
        server = self.tmux_server()
        if expected_server is not None and server != expected_server:
            raise ValueError("The tmux server changed. Refresh the archive.")
        entries = list(self.tmux_lanes(server))
        if self.pty:
            native = self.pty.lanes()
            active = {recovery_key(row["harness"], row["agent_session"]) for row in native
                      if row["state"] != "gone" and row["agent_session"]}
            entries = [entry for entry in entries if entry.conversation not in active]
            active.update(self.active_tmux_conversations(server))
            available = bool(self.pty.agent(self.env))
            for row in visible_lanes(native):
                if row["state"] != "gone" or not row["agent_session"] or not native_scope(self.args, row):
                    continue
                entry = SavedLane.local(row, available)
                if entry.conversation not in active:
                    entries.append(entry)
        newest = sorted(entries, key=lambda entry: (entry.available, entry.updated_at, entry.record), reverse=True)
        unique = {}
        for entry in newest:
            unique.setdefault(entry.conversation, entry)
        return sorted(unique.values(), key=lambda entry: (entry.updated_at, entry.name), reverse=True)

    def resume(self, selection, key="", request=None):
        home = Path(self.env.get("HOME", Path.home()))
        state = Path(self.env.get("XDG_STATE_HOME", home / ".local/state")) / "pitwall"
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(os.open(state / "archive.lock", os.O_CREAT | os.O_RDWR, 0o600), "r+b") as owner:
            flock(owner, LOCK_EX)
            entry = next((item for item in self.entries() if hmac.compare_digest(item.selection(key), selection)), None)
            if entry is None or not entry.available:
                raise ValueError("Saved lane changed or is unavailable")
            if entry.backend == "pty":
                if request is None:
                    raise ValueError("Local terminal recovery requires a request receipt")
                row = self.pty.row(entry.record)
                if row["state"] != "gone" or SavedLane.local(row) != entry or not native_scope(self.args, row):
                    raise ValueError("Saved lane changed or is unavailable")
                self.pty.start({"name": entry.name, "workspace": entry.workspace}, entry.folder,
                               self.pty.agent(self.env), request, self.env, previous=row)
            else:
                command([str(PITWALL), "restore", "--one", entry.session, "--record", entry.record,
                         "--server", entry.server, "--closed"], self.env)
            return entry


def main():
    parser = argparse.ArgumentParser(prog="pitwall archive")
    parser.add_argument("--json", action="store_true", help="print the available saved lanes as JSON")
    parser.add_argument("--resume", metavar="ID", help="resume the exact saved entry shown by --json")
    parser.add_argument("--server", help=argparse.SUPPRESS)
    parser.add_argument("--pty-state", type=Path, help="directory holding Local PTY records")
    parser.add_argument("--pty-host", type=Path, help="path to the pitwall-pty executable")
    args = parser.parse_args()
    args.workspace, args.root, args.exact_root, args.pty = None, [], [], None
    home = Path(os.environ.get("HOME", Path.home()))
    state = Path(os.environ.get("XDG_STATE_HOME", home / ".local/state"))
    directory = args.pty_state or Path(os.environ.get("PITWALL_PTY_STATE", state / "pitwall/pty"))
    host = args.pty_host or os.environ.get("PITWALL_PTY_HOST") or shutil.which("pitwall-pty")
    if args.resume and not SELECTION_ID.fullmatch(args.resume):
        parser.error("--resume requires an archive ID from --json.")
    try:
        if directory.is_dir():
            args.pty = PtyLanes(directory, host)
        archive = RecoveryArchive(args, os.environ)
        if args.resume:
            entry = archive.resume(args.resume, request=str(uuid4()))
            print(f"Resume requested for {entry.name}.")
            return
        entries = archive.entries(expected_server=args.server)
        if args.json:
            print(json.dumps([entry.public(include_folder=True) for entry in entries]))
        else:
            for entry in entries:
                status = "" if entry.available else " · Unavailable"
                print(f"{entry.name}\t{entry.agent}\t{entry.workspace}\t{entry.backend}{status}\t{entry.selection()}")
    except (OSError, subprocess.SubprocessError, ValueError):
        parser.exit(1, "pitwall archive: the selected archive or lane is unavailable. Refresh before resuming.\n")


if __name__ == "__main__":
    main()
