"""Serve a Pitwall workspace on loopback."""

import argparse
import base64
import gzip
import hashlib
import hmac
import importlib
import io
import json
import os
import plistlib
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zlib
from collections import deque
from fcntl import LOCK_EX, flock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from select import POLLIN, poll
from threading import BoundedSemaphore, Event, Lock, Thread
from urllib.parse import parse_qs, urlencode, urlsplit

# Isolated Python omits the script directory from its import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pitwall_codex import codex_sessions
from pitwall_launch import AGENTS, agent_choices, discover_agents
from pitwall_pty import PROMPT_LIMIT, PtyLanes, TARGET as PTY_TARGET
from pitwall_tmux import read_lanes


ROOT = Path(__file__).resolve().parent.parent
SERVICE_LABEL = "co.mateonunez.pitwall.mobile"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/bootstrap.js": ("bootstrap.js", "text/javascript"),
    "/app.css": ("app.css", "text/css"),
    "/drafts.mjs": ("drafts.mjs", "text/javascript"),
    "/agent-receipts.mjs": ("agent-receipts.mjs", "text/javascript"),
    "/agent-launch.js": ("agent-launch.js", "text/javascript"),
    "/review.js": ("review.js", "text/javascript"),
    "/projection-example.json": ("projection-example.json", "application/json"),
    "/app.js": ("app.js", "text/javascript"),
    "/components.js": ("components.js", "text/javascript"),
    "/controls.js": ("controls.js", "text/javascript"),
    "/design.mjs": ("design.mjs", "text/javascript"),
    "/terminal.js": ("terminal.js", "text/javascript"),
    "/terminal-history.js": ("terminal-history.js", "text/javascript"),
    "/notifications.js": ("notifications.js", "text/javascript"),
    "/sw.js": ("sw.js", "text/javascript"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/icon.png": ("icon.png", "image/png"),
    "/vendor/xterm.js": ("vendor/xterm.js", "text/javascript"),
    "/vendor/project-picker.js": ("vendor/project-picker.js", "text/javascript"),
    "/vendor/xterm.css": ("vendor/xterm.css", "text/css"),
    "/vendor/xterm-LICENSE.txt": ("vendor/xterm-LICENSE.txt", "text/plain"),
    "/fonts/geist-latin.woff2": ("fonts/geist-latin.woff2", "font/woff2"),
    "/fonts/Geist-LICENSE.txt": ("fonts/Geist-LICENSE.txt", "text/plain"),
}
PROVIDERS = {"claude": "Claude", "codex": "Codex"}
REQUEST_ID = re.compile(r"[a-f0-9-]{36}")
RECOVERY_KEY = re.compile(r"[a-f0-9]{64}")
REQUEST_RESULTS = {
    "start": {204: b"", 409: b"Could not start this agent in the selected workspace.",
              503: b"Start status unknown. Check the workspace before retrying."},
    "restore": {204: b"", 409: b"This saved lane has changed or could not be resumed.",
                503: b"Resume status unknown. Check the workspace before retrying."},
    "text": {204: b"", 409: b"Could not confirm the text insertion. Check the terminal before retrying.",
             503: b"Text insertion status unknown. Check the terminal before retrying."},
}
RECEIPTS_UNAVAILABLE = (503, b"Could not read or save the receipt. Check the workspace before retrying.")
STATES = {"asking", "failed", "done", "working", "monitoring", "idle", "draft"}
SNAPSHOT_ERRORS = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError)
TARGET = re.compile(rf"(?:%[0-9]+,[0-9]+:[0-9]+,[0-9]+|{PTY_TARGET.pattern})")
STREAM_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
PROJECTION_LIMIT = 1024 * 1024
VIEWER_LIMIT = 6 * 1024 * 1024
# Projections 0.4.0 Island workflow export, with its nonce and document excluded.
VIEWER_DIGEST = "217408f0deda628e7ac480d5ccfe09cb416c5d2f73faab8164790c79bdb60813"
VIEWER_SAMPLE_DIGEST = "ae3c709a18a6157963fb2496e42af8f492d4593cc6964112f700c41fad2e9c3e"
VIEWER_DOCUMENT = re.compile(rb'(<script type="application/json" id="projections-export">\{"document":")([A-Za-z0-9+/=]+)(")')
VIEWER_NONCE = re.compile(rb'<script type="module" nonce="([a-f0-9]{32})">')
VIEWER_RENDERERS = {"github-actions", "graph", "graph-horizontal", "dag", "architecture", "infrastructure", "dependencies"}
VIEWER_POLICY = "sandbox allow-scripts; frame-ancestors 'self'; connect-src 'none'; base-uri 'none'; form-action 'none'"

REVIEW_REVISION = re.compile(r"[0-9]{1,20}:[0-9]{1,20}")
CURRENT_REQUEST = "#{?#{@pitwall_request},#{@pitwall_request},#{@pitwall_since}}"
REQUEST_REVISION = re.compile(r"[0-9]+(?:[.:][0-9]+)*")
CURRENT_REVIEW = "#{?#{@pitwall_since},#{@pitwall_since},0}:#{?#{@pitwall_review_generation},#{@pitwall_review_generation},0}"
RESULT_SAVED = "#{&&:#{!=:#{@pitwall_result_since},},#{==:#{@pitwall_result_session},#{@pitwall_session}}}"
RESULT_GENERATION = "#{?#{@pitwall_review_generation},#{@pitwall_review_generation},0}"
CURRENT_RESULT = (f"#{{?{RESULT_SAVED},#{{@pitwall_result_since}}:{RESULT_GENERATION},"
                  f"#{{?#{{==:#{{E:@pitwall-state-fmt}},done}},{CURRENT_REVIEW},}}}}")
# Older tmux versions leave unsupported format variables empty.
FRAME = ("#{pane_width} #{pane_height} #{cursor_x} #{cursor_y} "
         "#{?#{==:#{cursor_flag},0},0,1} #{?keypad_cursor_flag,1,0} #{?keypad_flag,1,0} #{?bracket_paste_flag,1,0}")
SGR = re.compile(r"\x1b\[[0-9;:]*m")
SCREEN_ESCAPE = re.compile(r"\x1b\[[0-9;:]*[ABCDEFGHJKXdfm]|[\r\x08]")
ESCAPES = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x09\x0b-\x1f\x7f-\x9f]")
TEXT_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def read_command(args, env, *, timeout=3):
    return subprocess.run(
        args, env=env, stdin=subprocess.DEVNULL, capture_output=True,
        check=True, timeout=timeout, encoding="utf-8", errors="replace",
    ).stdout


def usage_rows(output, now):
    rows = []
    for token in output.split():
        fields = token.split(":")
        if len(fields) != 5:
            continue
        provider, window, percent, reset, _ = fields
        if provider not in PROVIDERS or window not in ("5h", "wk"):
            continue
        try:
            percent, reset = int(percent), int(reset)
        except ValueError:
            continue
        if 0 <= percent <= 100 and (reset == 0 or reset > now):
            rows.append({"provider": PROVIDERS[provider], "window": window, "percent": percent, "reset": reset})
    return rows


def terminal_target(row):
    if row.get("backend") == "pty":
        return row["id"]
    return f'{row["id"]},{row["server"]},{row["pane_pid"]}'


def conversation_id(row):
    session = row.get("agent_session", "")
    return recovery_key(row["harness"], session) if session else ""


def request_revision(row):
    return str(row.get("request") or row["since"] or "")


def lane_result(row):
    revision = row.get("result")
    if not revision or not REVIEW_REVISION.fullmatch(revision):
        return None
    return {"id": revision, "completedAt": int(revision.split(":")[0]) or None,
            "outcome": "failed" if row.get("result_outcome") == "failed" else "done",
            "reviewedAt": row.get("result_reviewed_at")}


def bookmarks_enabled(args):
    return args.control and not (args.workspace or args.root or args.exact_root)


def codex_snapshot(args):
    roots = [Path(root) for root in args.root]
    exact_roots = [Path(root) for root in args.exact_root]
    if not roots and not exact_roots:
        raise ValueError("A Codex workspace requires a project scope.")
    try:
        moved = any(root.resolve(strict=True) != root or not root.is_dir() for root in roots + exact_roots)
    except (OSError, RuntimeError):
        moved = True
    if moved:
        raise ValueError("A configured project scope has moved.")
    lanes = []
    for session, folder in codex_sessions(args.codex_socket):
        if not folder.is_absolute() or session["state"] not in STATES:
            continue
        try:
            folder = folder.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not folder.is_dir() or not (folder in exact_roots or any(folder.is_relative_to(root) for root in roots)):
            continue
        lanes.append({
            "name": session["name"],
            "agent": session["agent"],
            "workspace": folder.name or "Codex",
            "state": session["state"],
            "conversation": recovery_key(session["agent"], session["conversation"]),
            "unread": False,
        })
    return {"workspace": "Codex sessions", "updatedAt": int(time.time()), "lanes": lanes, "usage": [],
            "control": False, "bookmarks": False}


def snapshot(args, env):
    if getattr(args, "codex_socket", None):
        return codex_snapshot(args)
    rows = workspace_tmux_rows(args, env)
    pty = getattr(args, "pty", None)
    if pty:
        native = [row for row in pty.lanes() if native_scope(args, row)]
        replaced = {row["previous"] for row in native if row["pane_pid"] or row["agent_session"]}
        rows.extend(row for row in native if row["id"] not in replaced)
    lanes = []
    seen = set()
    for row in rows:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        state = row["display_state"]
        if state in STATES or row.get("backend") == "pty":
            lane = {
                "name": row["window"][:100],
                "agent": row["harness"][:30],
                "workspace": row["session"][:100],
                "project": row["origin"] or row["session"],
                "state": state,
                "unread": row["unread"],
                "since": row["since"],
                "urgent": state == "asking" and row["urgent"],
                "monitoring": row["monitoring"],
                "favorite": row["favorite"],
            }
            if row.get("backend") == "pty":
                lane["backend"] = "pty"
                if args.control and state == "gone" and row["agent_session"] and pty.agent(env):
                    lane["resume"] = row["id"]
                    lane["conversation"] = conversation_id(row)
            if args.terminal and row["pane_pid"]:
                lane["terminal"] = terminal_target(row)
                lane["conversation"] = conversation_id(row)
                result = lane_result(row)
                if result:
                    lane["result"] = result
                if state == "asking":
                    lane["request"] = request_revision(row)
                    if row["question"]:
                        lane["question"] = row["question"]
                if row["unread"] and row["review"]:
                    lane["review"] = row["review"]
            lanes.append(lane)
    now = int(time.time())
    quotas = []
    if args.include_usage:
        try:
            output = read_command(
                ["tmux", "display-message", "-p", "#{?#{==:#{@pitwall-quota},off},,#{@pitwall_quota_data}}"], env,
            )
        except (OSError, subprocess.SubprocessError):
            output = ""
        quotas = usage_rows(output, now)
    title = args.workspace or ("Projects" if args.root or args.exact_root else "All agents")
    return {"workspace": title, "updatedAt": now, "lanes": lanes, "usage": quotas, "control": args.control,
            "bookmarks": bookmarks_enabled(args)}


def workspace_tmux_rows(args, env):
    try:
        return read_lanes(args.workspace, args.root, args.exact_root, env)
    except (OSError, subprocess.SubprocessError):
        if getattr(args, "pty", None):
            return []
        raise


def native_scope(args, row):
    folder = Path(row["folder"])
    try:
        return folder.resolve(strict=True) == folder and folder.is_dir() and in_recovery_scope(args, row["session"], str(folder))
    except (OSError, RuntimeError):
        return False


def scoped_lane(args, env, target, conversation=None, *, ended=False):
    if PTY_TARGET.fullmatch(target):
        pty = getattr(args, "pty", None)
        if pty is None:
            raise ValueError("Local terminals are disabled")
        row = pty.row(target)
        if not native_scope(args, row) or (row["state"] == "gone" if not ended else row["state"] != "gone"):
            raise ValueError("Terminal unavailable")
        if conversation is not None and conversation_id(row) != conversation:
            raise ValueError("The agent session changed")
        return row
    if ended:
        raise ValueError("Invalid local terminal")
    rows = read_lanes(args.workspace, args.root, args.exact_root, env)
    for row in rows:
        if terminal_target(row) == target and row["display_state"] in STATES:
            if conversation is not None and conversation_id(row) != conversation:
                raise ValueError("The agent session changed")
            return row
    raise ValueError("Terminal unavailable")


def recovery_key(agent, session):
    return hashlib.sha256(f"{agent}\n{session}".encode()).hexdigest()


def in_recovery_scope(args, workspace, folder):
    if args.workspace and workspace != args.workspace:
        return False
    return (not (args.root or args.exact_root) or folder in args.exact_root
            or any(Path(folder).is_relative_to(root) for root in args.root))


def recovery_progress(args, env, key):
    fields = ("#{pane_id},#{pid}:#{start_time},#{pane_pid}\t#{@pitwall_harness}\t#{@pitwall_session}"
              "\t#{@pitwall_resume_pending}\t#{@pitwall_resumed_session}\t#{session_name}"
              "\t#{pane_current_path}\t#{E:@pitwall-state-fmt}")
    panes = read_command(["tmux", "list-panes", "-a", "-f", "#{?pane_dead,0,1}", "-F", fields], env)
    ready = set()
    starting = False
    for line in panes.splitlines():
        values = line.split("\t")
        if len(values) != 8:
            continue
        target, agent, session, pending, confirmed, workspace, folder, state = values
        harness = pending.partition(":")[0] if pending else agent
        if not session or recovery_key(harness, session) != key or not in_recovery_scope(args, workspace, folder):
            continue
        if pending:
            starting = True
        elif confirmed == session and state in STATES and TARGET.fullmatch(target):
            ready.add(target)
    if len(ready) == 1:
        return {"state": "ready", "terminal": ready.pop(), "conversation": key}
    return {"state": "starting" if starting else "unconfirmed"}


def saved_lanes(args, env, key):
    server = read_command(["tmux", "display-message", "-p", "#{pid}:#{start_time}"], env).strip()
    if not REVIEW_REVISION.fullmatch(server):
        raise ValueError("Workspace unavailable")
    plans = read_command([str(ROOT / "bin/pitwall"), "restore", "--list", "--all", "--server", server], env)
    entries = []
    for record in plans.split("\n"):
        fields = record.split("\t")
        if len(fields) != 9:
            continue
        agent, sid, folder, workspace, _, name, _, _, updated = fields
        if not in_recovery_scope(args, workspace, folder):
            continue
        if args.root or args.exact_root:
            path = Path(folder)
            if not path.is_dir() or path.resolve() != path:
                continue
        choice = hmac.new(key.encode(), f"{server}\n{record}".encode(), hashlib.sha256).hexdigest()
        receipt_key = recovery_key(agent, sid)
        entries.append(({"id": choice, "receiptKey": receipt_key, "agent": agent[:30], "name": name[:100],
                         "workspace": workspace[:100], "updatedAt": int(updated)}, sid, server, record))
    return sorted(entries, key=lambda entry: entry[0]["updatedAt"], reverse=True)


def bookmark_action(args, env, payload):
    action, name = payload["action"], payload["name"]
    if action not in ("save", "resume") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name):
        raise ValueError("Invalid bookmark.")
    server = read_command(["tmux", "display-message", "-p", "#{pid}:#{start_time}"], env).strip()
    if not REVIEW_REVISION.fullmatch(server):
        raise ValueError("Workspace unavailable.")
    command = [str(ROOT / "bin/pitwall"), "bookmark", action, name]
    if action == "resume":
        command.extend(("", server))
    elif "lane" in payload:
        target, conversation = payload["lane"], payload["conversation"]
        if not TARGET.fullmatch(target) or not RECOVERY_KEY.fullmatch(conversation):
            raise ValueError("Invalid lane.")
        row = scoped_lane(args, env, target, conversation)
        command.extend((row["id"], server, row["agent_session"], row["action_target"]))
    else:
        command.extend(("--all", server))
    return read_command(command, env, timeout=15).strip().splitlines()[-1]


def resume_agent(args, env, choice, key):
    entry = next((row for row in saved_lanes(args, env, key) if hmac.compare_digest(row[0]["id"], choice)), None)
    if entry is None:
        raise ValueError("Saved lane changed")
    _, sid, server, record = entry
    read_command([str(ROOT / "bin/pitwall"), "restore", "--one", sid,
                  "--server", server, "--record", record, "--closed"], env)


def workspace_health(env):
    try:
        loaded = read_command(["tmux", "display-message", "-p", "#{?@pitwall-state-fmt,1,0}"], env).strip()
    except (OSError, subprocess.SubprocessError):
        return "tmux-unavailable"
    return "ready" if loaded == "1" else "pitwall-not-loaded"


def format_literal(value):
    return value.replace("#", "##").replace(",", "#,").replace("}", "#}")


def in_pane(args, env, row, command, *, bracketed=False, review=None, result=None, anchor=False, request=None):
    pane = row["id"]
    target = pane
    if args.workspace or anchor:
        target = f'{row["tab"]}.{pane}'
    guard = f'#{{==:#{{pid}}:#{{start_time}},{row["server"]}}}'
    checks = [
        f'#{{==:#{{pane_pid}},{row["pane_pid"]}}}',
        f"#{{==:#{{pane_id}},{pane}}}",
        "#{==:#{pane_dead},0}",
        "#{&&:#{E:@pitwall-state-fmt},#{!=:#{E:@pitwall-state-fmt},gone}}",
    ]
    if args.workspace or anchor:
        checks.append(f'#{{==:#{{session_name}},{format_literal(row["session"])}}}')
    if args.root or args.exact_root or anchor:
        checks.append(f'#{{==:#{{pane_current_path}},{format_literal(row["folder"])}}}')
    if bracketed:
        checks.append("#{==:#{bracket_paste_flag},1}")
    checks.append(
        f'#{{==:#{{pid}}:#{{start_time}}/#{{pane_id}}/#{{pane_pid}}/#{{@pitwall_harness}}/#{{@pitwall_session}},'
        f'{format_literal(row["action_target"])}}}'
    )
    if request is not None:
        checks.append(f"#{{&&:#{{==:#{{E:@pitwall-state-fmt}},asking}},#{{==:{CURRENT_REQUEST},{request}}}}}")
    if review is not None:
        checks.append(f"#{{&&:#{{==:#{{E:@pitwall-state-fmt}},done}},#{{==:{CURRENT_REVIEW},{review}}}}}")
    if result is not None:
        checks.append(f"#{{==:{CURRENT_RESULT},{result}}}")
    for check in checks:
        guard = f"#{{&&:{guard},{check}}}"
    output = read_command(["tmux", "if-shell", "-F", "-t", target, guard, command], env)
    if not output:
        raise ValueError("Terminal unavailable")
    return output


def start_agent(args, env, target, agent, conversation):
    row = scoped_lane(args, env, target, conversation)
    if not re.fullmatch(r"\$[0-9]+:@[0-9]+", row["tab"]):
        raise ValueError("Workspace unavailable")
    executable = discover_agents(env).get(agent)
    if not executable:
        raise ValueError("Agent is not in the tmux PATH")
    # tmux expands the start directory. Keep literal hash characters in saved paths.
    folder = shlex.quote(row["folder"].replace("#", "##"))
    command = shlex.quote("exec " + shlex.quote(executable))
    workspace = row["tab"].split(":", 1)[0]
    return in_pane(args, env, row, f"new-window -dP -t '{workspace}:' -c {folder} -- {command}", anchor=True)


def launch_projects(args, env):
    projects = {}
    home = Path(env.get("HOME", Path.home()))

    def add(workspace, folder, name=None):
        if not Path(folder).is_absolute() or not workspace or re.search(r"[.:\x00-\x1f\x7f]", workspace):
            return
        try:
            path = Path(folder).resolve(strict=True)
        except (OSError, ValueError, RuntimeError):
            return
        if not path.is_dir() or not in_recovery_scope(args, workspace, str(path)):
            return
        key = recovery_key(workspace, str(path))
        display = f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)
        projects.setdefault(key, ({"id": key, "name": name or path.name or workspace,
                                   "workspace": workspace, "folder": display}, str(path)))

    pty = getattr(args, "pty", None)
    rows = workspace_tmux_rows(args, env)
    if pty:
        rows.extend(row for row in pty.lanes() if native_scope(args, row))
    for row in rows:
        if row["state"] != "gone":
            add(args.workspace or row["origin"] or row["session"], row["folder"])
    for folder in args.root + args.exact_root:
        add(args.workspace or re.sub(r"[.:]", "-", Path(folder).name), folder)
    roots = read_command([str(ROOT / "bin/pitwall"), "_project-roots"], env)
    for line in roots.splitlines():
        fields = line.split("\t")
        if len(fields) != 4:
            continue
        recipe, label, workspace, folder = fields
        file = Path(recipe)
        if not folder and file.name != ".pitwall.toml":
            continue
        label = label or (file.parent.name if file.name == ".pitwall.toml" else file.stem)
        path = home / folder[2:] if folder.startswith("~/") else file.parent / folder
        add(workspace or label, path, label)
    return projects


def start_project(args, env, project, agent, request, backend="tmux", prompt=""):
    choice = launch_projects(args, env).get(project)
    if backend == "pty":
        pty = getattr(args, "pty", None)
        if not pty or agent != "codex" or choice is None:
            raise ValueError("Local Codex or project is unavailable")
        pty.start(*choice, pty.agent(env), request, env, prompt=prompt)
        return
    executable = discover_agents(env).get(agent)
    if choice is None or executable is None:
        raise ValueError("Selected project or agent is unavailable")
    details, folder = choice
    workspace = details["workspace"]
    server = read_command(["tmux", "display-message", "-p", "#{pid}:#{start_time}"], env).strip()
    if not REVIEW_REVISION.fullmatch(server):
        raise ValueError("Workspace unavailable")
    sessions = read_command(["tmux", "list-sessions", "-F", "#{session_id}\t#{session_name}"], env)
    session = next((line.split("\t", 1)[0] for line in sessions.splitlines()
                    if line.endswith("\t" + workspace)), None)
    if session is not None and not re.fullmatch(r"\$[0-9]+", session):
        raise ValueError("Workspace unavailable")
    location = f"new-window -dP -t '{session}:'" if session else f"new-session -dP -s {shlex.quote(workspace)}"
    directory = shlex.quote(folder.replace("#", "##"))
    title = shlex.quote(re.sub(r"[\x00-\x1f\x7f]+", " ", details["name"])[:100])
    command = shlex.quote("exec " + shlex.quote(executable))
    guard = f"#{{==:#{{pid}}:#{{start_time}},{server}}}"
    pane = read_command(["tmux", "if-shell", "-F", guard,
                         f"{location} -F '#{{pane_id}}' -n {title} -c {directory} -- {command}"], env).strip()
    if not re.fullmatch(r"%[0-9]+", pane):
        raise ValueError("New pane unavailable")
    try:
        tagged = read_command(["tmux", "if-shell", "-F", "-t", pane, guard,
                               f"set -pF -t {pane} @pitwall_launch_request '{request}:#{{pane_pid}}'; display-message -p tagged"], env)
    except (OSError, subprocess.CalledProcessError):
        tagged = ""
    if tagged.strip() != "tagged":
        raise subprocess.TimeoutExpired("confirm new pane", 3)


def resume_pty(args, env, target, conversation, request):
    row = scoped_lane(args, env, target, conversation, ended=True)
    details = {"name": row["window"], "workspace": row["session"]}
    args.pty.start(details, row["folder"], args.pty.agent(env), request, env, previous=row)


def launch_progress(args, env, request):
    if pty := getattr(args, "pty", None):
        target = "pty-" + request.replace("-", "")
        if PTY_TARGET.fullmatch(target) and (pty.path(target) / "lane.json").is_file():
            row = pty.row(target)
            if not native_scope(args, row):
                return {"state": "unconfirmed"}
            if row["pane_pid"]:
                return {"state": "ready", "terminal": target, "conversation": conversation_id(row)}
            return {"state": "starting" if row["starting"] else "ended"}
    fields = "#{pane_id}\t#{pane_pid}\t#{@pitwall_launch_request}"
    try:
        markers = read_command(["tmux", "list-panes", "-a", "-f", "#{?pane_dead,0,1}", "-F", fields], env)
    except (OSError, subprocess.SubprocessError):
        if getattr(args, "pty", None):
            return {"state": "unconfirmed"}
        raise
    panes = {fields[0] for line in markers.splitlines() if len(fields := line.split("\t")) == 3
             and fields[2] == f"{request}:{fields[1]}"}
    for row in read_lanes(args.workspace, args.root, args.exact_root, env):
        if row["id"] in panes and row["agent_session"] and row["display_state"] in STATES:
            return {"state": "ready", "terminal": terminal_target(row), "conversation": conversation_id(row)}
    return {"state": "starting" if panes else "unconfirmed"}


def lane_changed(env, *window):
    try:
        read_command([str(ROOT / "bin/pitwall"), "_lane-changed", *window], env)
    except (OSError, subprocess.SubprocessError):
        pass


def mark_read(args, env, target, revision, conversation):
    row = scoped_lane(args, env, target, conversation)
    if not row["unread"] or row["review"] != revision:
        raise ValueError("Review has changed")
    if row.get("backend") == "pty":
        args.pty.action(row, "read", result=revision)
        return
    pane = row["id"]
    in_pane(args, env, row, f"set -p -t {pane} @pitwall_state idle; "
            f"set -p -t {pane} @pitwall_reviewed 1; display-message -p yes", review=revision)
    lane_changed(env, row["tab"].split(":")[-1])


def scoped_result(args, env, target, revision, conversation):
    row = scoped_lane(args, env, target, conversation)
    if row.get("result") != revision:
        raise ValueError("Result has changed")
    return row


def review_git(row, env):
    git_env = dict(env, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    for variable in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        git_env.pop(variable, None)
    return ["git", "-c", "core.fsmonitor=false", "-C", row["folder"]], git_env


def nearby_review_repositories(row, env):
    folder = Path(row["folder"])
    if not folder.is_absolute():
        return {}
    folder = folder.resolve()
    home = Path(env.get("HOME", Path.home())).resolve()
    if home.is_relative_to(folder):
        return {}
    # Only inspect the context folder and its first level of containers, on demand.
    queue = deque([(folder, 0)])
    remaining = 400
    repositories = {}
    while queue and remaining and len(repositories) < 30:
        parent, depth = queue.popleft()
        try:
            with os.scandir(parent) as entries:
                for entry in entries:
                    remaining -= 1
                    if not entry.name.startswith(".") and entry.name not in ("node_modules", "vendor"):
                        if entry.is_dir(follow_symlinks=False):
                            path = Path(entry.path)
                            marker = path / ".git"
                            if marker.is_dir() or marker.is_file():
                                key = hashlib.sha256(os.fsencode(path)).hexdigest()
                                repositories[key] = path
                            elif depth == 0:
                                queue.append((path, 1))
                    if not remaining or len(repositories) >= 30:
                        break
        except OSError:
            continue
    return dict(sorted(repositories.items(), key=lambda item: str(item[1]).casefold()))


def review_repository(row, env, key):
    repositories = nearby_review_repositories(row, env)
    path = repositories.get(key)
    if path is None or path.resolve(strict=True) != path:
        raise ValueError("Selected repository is no longer available.")
    git, git_env = review_git(dict(row, folder=str(path)), env)
    root = read_command(git + ["rev-parse", "--show-toplevel"], git_env).removesuffix("\n")
    if Path(root).resolve(strict=True) != path:
        raise ValueError("Selected repository has a different working tree.")
    return path, repositories


def review_projection_directory(env):
    home = Path(env.get("HOME", Path.home()))
    state = Path(env.get("XDG_STATE_HOME", home / ".local" / "state"))
    return state / "pitwall" / "review-projections"


def review_projection_path(env, target, revision, conversation, repository="", automatic=False):
    identity = [target, revision, conversation]
    if repository:
        identity.append(repository)
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return review_projection_directory(env) / (f"{key}-automatic.json" if automatic else f"{key}.json")


def read_review_projection(env, row, target, revision, conversation, repository="", automatic=False):
    try:
        path = review_projection_path(env, target, revision, conversation, repository, automatic)
        stored = json.loads(path.read_bytes())
        return stored if stored["folder"] == row["folder"] and stored.get("repository", "") == repository else None
    except FileNotFoundError:
        return None


def viewer_parts(raw):
    match = VIEWER_DOCUMENT.search(raw)
    nonce = VIEWER_NONCE.search(raw)
    if not match or not nonce:
        raise ValueError("Provide the Projections 0.4.0 Pitwall Island HTML export.")
    start, end = match.span(2)
    if hashlib.sha256((raw[:start] + raw[end:]).replace(nonce[1], b"0" * 32)).hexdigest() != VIEWER_DIGEST:
        raise ValueError("This Projections viewer build is not supported.")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(match[2], validate=True))) as compressed:
            data = compressed.read(PROJECTION_LIMIT + 1)
        if len(data) > PROJECTION_LIMIT:
            raise ValueError("The viewer example is too large.")
        sample = json.loads(data)
        for side in ("before", "after"):
            execution = sample[side]["provenance"]["execution"]
            execution.pop("at", None)
            execution.pop("environment", None)
    except (OSError, EOFError, KeyError, TypeError, AttributeError, RecursionError, zlib.error) as error:
        raise ValueError("Invalid Projections viewer example.") from error
    digest = hashlib.sha256(json.dumps(sample, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if digest != VIEWER_SAMPLE_DIGEST:
        raise ValueError("The viewer must contain the Pitwall Island workflow example.")
    # WebKit cannot open a nested blob document from this opaque sandbox. The same renderer HTML can use a data URL.
    head = raw[:start].replace(b"frame-src blob:", b"frame-src data: blob:")
    tail = raw[end:].replace(b'url: URL.createObjectURL(new Blob([c], { type: "text/html" })), document:',
                             b'url: navigator.vendor.startsWith("Apple") ? "data:text/html;charset=utf-8,"'
                             b' + encodeURIComponent(c) : URL.createObjectURL(new Blob([c], { type: "text/html" })), document:')
    return head, match[2], tail


def load_projection_viewer(path):
    with path.open("rb") as source:
        raw = source.read(VIEWER_LIMIT + 1)
    if len(raw) > VIEWER_LIMIT:
        raise ValueError("Projection viewer export is too large.")
    viewer_parts(raw)
    return raw


def projection_summary(document, git, env):
    if document["format"] != "projections.comparison" or document["version"] != 0:
        raise ValueError("Provide a Projections v0 comparison document.")
    if (document["before"]["projection"]["id"] != document["after"]["projection"]["id"]
            or document["before"]["provenance"]["definitionDigest"] != document["after"]["provenance"]["definitionDigest"]):
        raise ValueError("Both commits must use the same projection definition.")
    revisions = {}
    sides = {}
    for side in ("before", "after"):
        entry = document[side]
        provenance = entry["provenance"]
        revision = provenance["revision"]
        commit = revision["commit"]
        if revision["kind"] != "commit" or revision["dirty"] or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", commit):
            raise ValueError("The projection must compare two commits.")
        objects = read_command(git + ["rev-parse", f"{commit}^{{commit}}", f"{commit}^{{tree}}"], env)
        if objects.splitlines() != [commit, provenance["execution"]["tree"]]:
            raise ValueError("The comparison does not match the lane repository.")
        revisions[side] = commit
        extraction = entry["extraction"]
        sides[side] = {collection: {item["id"]: item for item in extraction[collection]}
                       for collection in ("entities", "relationships")}
    changes = document["comparison"]["changes"]
    rows = []
    for change in changes[:60]:
        side = "before" if change["status"] == "removed" else "after"
        collection = change["collection"]
        items = sides[side][collection]
        entities = sides[side]["entities"]
        for key in change[side]:
            item = items[key]
            if collection == "relationships":
                label = " → ".join(entities[item[end]].get("label") or item[end] for end in ("from", "to"))
            else:
                label = item.get("label") or key
            sources = [entry["source"][:500] for entry in item.get("evidence", [])
                       if isinstance(entry.get("source"), str)]
            rows.append({"label": label[:240], "kind": item["kind"][:80],
                         "status": change["status"][:24], "files": sources[:8]})
    return {"title": document["after"]["projection"]["title"][:160], **revisions, "changes": rows[:60],
            "truncated": len(changes) > 60 or len(rows) > 60}


def save_review_projection(args, env, target, revision, conversation, document, repository=""):
    row = scoped_result(args, env, target, revision, conversation)
    path = review_repository(row, env, repository)[0] if repository else None
    git, git_env = review_git(dict(row, folder=str(path)) if path else row, env)
    try:
        projection = projection_summary(document, git, git_env)
    except (AttributeError, IndexError, KeyError, TypeError) as error:
        raise ValueError("Invalid Projections comparison document.") from error
    except subprocess.CalledProcessError as error:
        raise ValueError("The comparison commits are unavailable in the lane repository.") from error
    if scoped_result(args, env, target, revision, conversation)["folder"] != row["folder"]:
        raise ValueError("Worktree has changed.")
    path = review_projection_path(env, target, revision, conversation, repository)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = hashlib.sha256(json.dumps(projection, sort_keys=True).encode()).hexdigest()
    record = {"folder": row["folder"], "repository": repository, "id": identity, **projection}
    if document["after"]["projection"].get("renderer") in VIEWER_RENDERERS:
        encoded = gzip.compress(json.dumps(document, separators=(",", ":")).encode(), mtime=0)
        record["document"] = base64.b64encode(encoded).decode("ascii")
    save_private(path, json.dumps(record).encode())
    return projection["title"]


def attach_projection(args, env):
    with Path(args.attach_projection).open("rb") as source:
        data = source.read(PROJECTION_LIMIT + 1)
    if len(data) > PROJECTION_LIMIT:
        raise ValueError("The comparison document exceeds 1 MiB.")
    title = save_review_projection(args, env, args.lane, args.result, args.conversation, json.loads(data))
    print(f"Attached {title} to result {args.result}.")


def generate_commit_projection(git, env, base, head, changes):
    home = Path(env.get("HOME", Path.home()))
    executable = shutil.which("projections", path=env.get("PATH", "")) or str(home / ".local/bin/projections")
    if not os.access(executable, os.X_OK):
        return None
    paths = [path for path in changes.split("\0")[:60] if re.fullmatch(r"[a-zA-Z0-9._/ @+,=-]+", path)]
    if not paths:
        return None
    objects = read_command(git + ["rev-parse", "--path-format=absolute", "--git-path", "objects"], env).removesuffix("\n")
    if "\n" in objects:
        return None
    definition = {"id": "pitwall-review", "title": "Repository changes", "extractor": "repository-map",
                  "renderer": "graph", "inputs": {"include": paths}}
    workflow = next((path for path in paths if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path)), None)
    if workflow:
        definition.update(extractor="github-actions-jobs", renderer="github-actions", title=Path(workflow).name,
                          inputs={"workflowPath": workflow})
    with tempfile.TemporaryDirectory(prefix="pitwall-projection-") as directory:
        root = Path(directory)
        scratch = {key: env[key] for key in ("HOME", "PATH") if key in env}
        scratch.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        format = "sha256" if len(head) == 64 else "sha1"
        read_command(["git", "init", "--quiet", "--template=", f"--object-format={format}", directory], scratch)
        (root / ".git/HEAD").write_text(head + "\n")
        (root / ".git/objects/info/alternates").write_text(objects + "\n")
        definitions = root / ".github/projections"
        definitions.mkdir(parents=True)
        (definitions / "pitwall-review.json").write_text(json.dumps(definition))
        output = root / "comparison.json"
        read_command([executable, "compare", f"{base}..{head}", "-C", directory, "-p", "pitwall-review",
                      "--definition-revision", "working-tree", "--no-cache", "--output", str(output)], scratch)
        with output.open("rb") as stream:
            data = stream.read(PROJECTION_LIMIT + 1)
        if len(data) > PROJECTION_LIMIT:
            return None
        return json.loads(data)


def automatic_review_projection(args, env, row, git, git_env, target, revision, conversation, repository):
    saved = read_review_projection(env, row, target, revision, conversation, repository, automatic=True)
    if saved:
        return saved
    try:
        head = read_command(git + ["rev-parse", "--verify", "HEAD^{commit}"], git_env).strip()
    except subprocess.CalledProcessError:
        return None
    base = None
    for default in ("refs/remotes/origin/HEAD", "refs/heads/main", "refs/heads/master"):
        try:
            base = read_command(git + ["merge-base", default, head], git_env).strip()
            break
        except subprocess.CalledProcessError:
            continue
    source = "Branch changes"
    if not base or base == head:
        try:
            base = read_command(git + ["rev-parse", "--verify", f"{head}^1^{{commit}}"], git_env).strip()
        except subprocess.CalledProcessError:
            return None
        source = "Latest commit"
    changes = read_command(git + ["diff", "--name-only", "-z", "--no-ext-diff", "--no-textconv",
                                  "--no-renames", "--ignore-submodules=all", base, head, "--", "."], git_env)
    if not changes:
        return None
    record = {"folder": row["folder"], "repository": repository, "title": source, "source": source,
              "before": base, "after": head, "changes": [], "truncated": False}
    try:
        document = generate_commit_projection(git, git_env, base, head, changes)
        if document:
            record.update(projection_summary(document, git, git_env))
            encoded = gzip.compress(json.dumps(document, separators=(",", ":")).encode(), mtime=0)
            record["document"] = base64.b64encode(encoded).decode("ascii")
    except SNAPSHOT_ERRORS + (AttributeError, IndexError, RecursionError):
        pass
    if scoped_result(args, env, target, revision, conversation)["folder"] != row["folder"]:
        raise ValueError("Worktree has changed.")
    path = review_projection_path(env, target, revision, conversation, repository, automatic=True)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    record["id"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    save_private(path, json.dumps(record).encode())
    return record


def result_evidence(args, env, target, revision, conversation, file=None, comparison="", repository="", automatic=False):
    row = scoped_result(args, env, target, revision, conversation)
    repositories = {}
    folder = Path(row["folder"])
    if repository:
        folder, repositories = review_repository(row, env, repository)
    git, git_env = review_git(dict(row, folder=str(folder)), env)
    projection = None
    if comparison or automatic:
        stored = read_review_projection(env, row, target, revision, conversation, repository)
        if comparison and (not stored or stored["id"] != comparison):
            stored = read_review_projection(env, row, target, revision, conversation, repository, automatic=True)
        elif automatic and not stored:
            stored = automatic_review_projection(args, env, row, git, git_env, target, revision, conversation, repository)
        if stored:
            projection = {key: value for key, value in stored.items() if key not in ("folder", "repository", "document")}
            projection["hasDocument"] = bool(stored.get("document"))
            projection["viewer"] = projection["hasDocument"]
    if comparison and (projection is None or comparison != projection["id"]):
        raise ValueError("Comparison has changed")
    reason = None
    entries = []
    if projection:
        refs = [projection["before"], projection["after"]]
        changes = read_command(git + ["diff", "--name-status", "-z", "--no-ext-diff", "--no-textconv",
                                      "--no-renames", "--ignore-submodules=all", *refs, "--", "."], git_env)
        fields = changes.split("\0")[:-1]
        entries = list(zip(fields[::2], fields[1::2]))
    else:
        try:
            changes = read_command(git + ["status", "--porcelain=v1", "-z", "--untracked-files=normal",
                                          "--no-renames", "--ignore-submodules=all", "--", "."], git_env)
            entries = [(item[:2].strip(), item[3:]) for item in changes.split("\0") if item]
        except subprocess.CalledProcessError as error:
            reason = ("not-a-worktree" if any(message in error.stderr for message in
                      ("not a git repository", "must be run in a work tree")) else "unavailable")
        except (OSError, subprocess.SubprocessError):
            reason = "unavailable"
    files = [{"status": status, "name": name[:500],
              "preview": status != "??" and len(name) <= 500 and "\ufffd" not in name}
             for status, name in entries[:60]]
    if file is None:
        evidence = {"available": reason is None, "reason": reason, "count": len(entries), "files": files}
        if projection:
            visible_files = {file["name"] for file in files if file["preview"]}
            for change in projection["changes"]:
                change["files"] = [source for source in change["files"] if source in visible_files]
            evidence["projection"] = projection
    else:
        if not any(item["name"] == file and item["preview"] for item in files):
            raise ValueError("File has changed or is not available for preview")
        root = read_command(git + ["rev-parse", "--show-toplevel"], git_env).removesuffix("\n")
        command = ["git", "-c", "core.fsmonitor=false", "-c", "core.bigFileThreshold=1m",
                   "--literal-pathspecs", "-C", root, "diff", "--no-ext-diff", "--no-textconv",
                   "--no-color", "--no-renames", "--ignore-submodules=all"]
        if projection:
            patch = read_command(command + refs + ["--", file], git_env)
        else:
            patch = read_command(command + ["--cached", "--", file], git_env)
            patch += read_command(command + ["--", file], git_env)
        limit = 48 * 1024
        encoded = patch.encode("utf-8")
        evidence = {"diff": encoded[:limit].decode("utf-8", errors="ignore"), "truncated": len(encoded) > limit}
    latest = scoped_result(args, env, target, revision, conversation)
    if latest["folder"] != row["folder"] or (repository and folder.resolve(strict=True) != folder):
        raise ValueError("Worktree has changed")
    if file is None:
        if reason == "not-a-worktree" and not repository:
            repositories = nearby_review_repositories(row, env)
        if repositories:
            context = Path(row["folder"]).resolve()
            evidence["repositories"] = [{"id": key, "name": str(path.relative_to(context))}
                                        for key, path in repositories.items()]
            evidence["repository"] = repository
    return evidence


def complete_result_review(args, env, target, revision, conversation):
    row = scoped_result(args, env, target, revision, conversation)
    if row.get("backend") == "pty":
        args.pty.action(row, "review", result=revision)
        return
    pane = row["id"]
    result = lane_result(row)
    now = int(time.time())
    # Snapshot legacy unread panes too, so seeing them later cannot erase a completed review.
    review_time = f"#{{?@pitwall_result_reviewed,#{{@pitwall_result_reviewed}},{now}}}"
    reviewed = f"#{{?{RESULT_SAVED},{review_time},{now}}}"
    # A completion can still be in the review queue while the agent works on a new turn.
    unread = f"#{{&&:#{{==:#{{E:@pitwall-state-fmt}},done}},#{{==:{CURRENT_REVIEW},{revision}}}}}"
    output = in_pane(args, env, row, f"set -pF -t {pane} @pitwall_result_reviewed '{reviewed}'; "
                     f"set -p -t {pane} @pitwall_result_since {result['completedAt'] or 0}; "
                     f"set -pF -t {pane} @pitwall_result_session '#{{@pitwall_session}}'; "
                     f"set -p -t {pane} @pitwall_result_outcome {result['outcome']}; "
                     f"if-shell -F -t {pane} '{unread}' "
                     f"'set -p -t {pane} @pitwall_state idle; set -p -t {pane} @pitwall_reviewed 1; "
                     "display-message -p acknowledged' 'display-message -p reviewed'",
                     result=revision)
    if output.strip() == "acknowledged":
        lane_changed(env, row["tab"].split(":")[-1])


def set_favorite(args, env, target, favorite, conversation):
    row = scoped_lane(args, env, target, conversation)
    if row.get("backend") == "pty":
        args.pty.action(row, "favorite", favorite=favorite)
        return
    in_pane(args, env, row, f"set -p -t {row['id']} @pitwall_favorite {int(favorite)}; display-message -p yes")
    lane_changed(env)


def terminal_frame(args, env, row, *, request=None, stream=None):
    if row.get("backend") == "pty":
        frame = args.pty.action(row, "frame", request=request, stream=stream)
        # Keep the same screen encoding as tmux and ignore terminal device commands.
        frame["screen"] = ESCAPES.sub(lambda match: match[0] if SCREEN_ESCAPE.fullmatch(match[0]) else "", frame["screen"])
        return frame
    pane = row["id"]
    output = in_pane(args, env, row, f"display-message -p -t {pane} '{FRAME}'; capture-pane -ep -t {pane}")
    dimensions, _, screen = output.partition("\n")
    cols, rows, x, y, cursor, cursor_keys, keypad, bracketed_paste = map(int, dimensions.split())
    # Colors survive, but the captured pane cannot instruct the browser terminal to send input.
    screen = ESCAPES.sub(lambda match: match[0] if SGR.fullmatch(match[0]) else "", screen)
    return {"cols": cols, "rows": rows, "x": x, "y": y, "cursor": bool(cursor),
            "cursorKeys": bool(cursor_keys), "keypad": bool(keypad),
            "bracketedPaste": bool(bracketed_paste), "screen": screen.removesuffix("\n")}


def terminal_input(args, env, row, data, bracketed, *, request=None, stream=None):
    if row.get("backend") == "pty":
        args.pty.action(row, "input", text=data.decode(), literal=bracketed, request=request, stream=stream)
        return
    keys = " ".join(f"{byte:02x}" for byte in data)
    pane = row["id"]
    in_pane(args, env, row, f"send-keys -t {pane} -H {keys}; display-message -p -- sent",
            bracketed=bracketed, request=request)


def input_bytes(text, literal):
    bracketed = False
    if literal:
        if TEXT_CONTROLS.search(text):
            raise ValueError("Invalid literal terminal text")
        text = text.replace("\r\n", "\r").replace("\n", "\r")
        bracketed = "\r" in text or "\t" in text
    data = text.encode("utf-8")
    if not 1 <= len(data) <= 1024:
        raise ValueError("Invalid input length")
    if bracketed:
        data = b"\x1b[200~" + data + b"\x1b[201~"
    return data, bracketed


def terminal_update(args, env, row):
    if row.get("backend") == "pty":
        return args.pty.action(row, "preview")
    pane = row["id"]
    output = in_pane(args, env, row, f"capture-pane -p -t {pane} -S -160; display-message -p -- captured")
    return {"output": output.removesuffix("captured\n")[-65536:]}


def terminal_reader(args, env, target, capture, row=None, *, conversation=None):
    def read():
        nonlocal row
        if row is None:
            row = scoped_lane(args, env, target, conversation)
        if row.get("backend") == "pty":
            # Recheck the project on each capture. The host checks the session and request atomically.
            if not native_scope(args, row):
                raise ValueError("Terminal unavailable")
            return capture(args, env, row)
        try:
            return capture(args, env, row)
        except (ValueError, subprocess.CalledProcessError):
            newer = scoped_lane(args, env, target)
            if conversation_id(newer) != conversation_id(row):
                raise
            if all(newer[field] == row[field] for field in ("folder", "session", "tab")):
                raise
            row = newer
            return capture(args, env, row)
    return read


class TerminalStream:
    def __init__(self, target, conversation, request=None):
        self.target = target
        self.conversation = conversation
        self.request = request
        self.token = secrets.token_urlsafe(32)
        self.next_sequence = 1
        self.acknowledged = 0
        self.closed = False
        self.lock = Lock()
        self.wake = Event()

    def send(self, sequence, args, env, data, bracketed, *, recorded=False):
        with self.lock:
            if self.closed or sequence > self.next_sequence:
                raise ValueError("Terminal input is no longer current")
            if sequence < self.next_sequence:
                if not recorded and sequence <= self.acknowledged:
                    return
                raise ValueError("Terminal input was not acknowledged")
            if self.acknowledged + 1 != sequence:
                raise ValueError("Reopen the terminal after an unacknowledged input")
            row = scoped_lane(args, env, self.target, self.conversation)
            # A timeout can follow delivery. Consume the sequence before running tmux.
            self.next_sequence += 1
            terminal_input(args, env, row, data, bracketed, request=self.request, stream=self.token)
            self.acknowledged = sequence
            self.wake.set()

    def resize(self, args, env, cols, rows):
        with self.lock:
            if self.closed or not PTY_TARGET.fullmatch(self.target):
                raise ValueError("Local terminal control is no longer current")
            row = scoped_lane(args, env, self.target, self.conversation)
            args.pty.action(row, "resize", cols=cols, rows=rows, request=self.request, stream=self.token)
            self.wake.set()

    def close(self):
        with self.lock:
            self.closed = True
            self.wake.set()


def save_private(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def request_result(run):
    try:
        run()
    except (OSError, ValueError, subprocess.CalledProcessError):
        return 409
    except subprocess.TimeoutExpired:
        return 503
    return 204


class RequestReceipts:
    limit = 128

    def __init__(self, args, env):
        home = Path(env.get("HOME", Path.home()))
        self.directory = Path(env.get("XDG_STATE_HOME", home / ".local" / "state")) / "pitwall" / "mobile-requests"
        socket_path = env.get("TMUX", "").split(",", 1)[0]
        scope = [str(Path(socket_path).resolve()) if socket_path else None, args.tailscale_user, args.origin or args.port, args.workspace,
                 sorted(set(args.root)), sorted(set(args.exact_root))]
        if pty := getattr(args, "pty", None):
            scope.append(str(pty.directory))
        name = hashlib.sha256(json.dumps(scope).encode()).hexdigest()
        self.file = self.directory / (name + ".json")
        self.lock = self.directory / (name + ".lock")

    def read(self):
        try:
            records = json.loads(self.file.read_bytes())
        except FileNotFoundError:
            return {}
        if not isinstance(records, dict) or len(records) > self.limit:
            raise ValueError("Invalid request receipts")
        return records

    def lookup(self, request, expected_kind=None):
        try:
            records = self.read()
            if request not in records:
                return 404, b"No receipt available. Check the workspace before retrying."
            _, kind, status = records[request]
            if expected_kind is not None and kind != expected_kind:
                return 404, b"No matching receipt available."
            return status, REQUEST_RESULTS[kind][status]
        except SNAPSHOT_ERRORS:
            return RECEIPTS_UNAVAILABLE

    def submit(self, request, identity, run):
        kind = identity[0]
        fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with os.fdopen(os.open(self.lock, os.O_CREAT | os.O_RDWR, 0o600), "r+b") as owner:
                flock(owner, LOCK_EX)
                records = self.read()
                if request in records:
                    previous, previous_kind, status = records[request]
                    if (previous, previous_kind) != (fingerprint, kind):
                        return 409, b"Request already used."
                    return status, REQUEST_RESULTS[kind][status]
                if len(records) >= self.limit:
                    records.pop(next(iter(records)))
                # Claim the request before tmux runs so a crash cannot cause a duplicate mutation.
                records[request] = [fingerprint, kind, 503]
                save_private(self.file, json.dumps(records).encode())
                status = request_result(run)
                records[request][2] = status
                save_private(self.file, json.dumps(records).encode())
                return status, REQUEST_RESULTS[kind][status]
        except SNAPSHOT_ERRORS:
            return RECEIPTS_UNAVAILABLE


def valid_subscription(payload):
    endpoint = payload["endpoint"]
    keys = payload["keys"]
    uri = urlsplit(endpoint)
    if (uri.scheme != "https" or uri.netloc != uri.hostname or not uri.path.startswith("/")
            or uri.fragment or len(endpoint) > 2048
            or re.search(r"[^!-~]", endpoint)
            or not (uri.hostname in ("fcm.googleapis.com", "updates.push.services.mozilla.com")
                    or re.fullmatch(r"[a-z0-9-]+\.push\.apple\.com", uri.hostname or ""))):
        raise ValueError("Invalid push endpoint")
    for key, length in (("p256dh", 87), ("auth", 22)):
        if not re.fullmatch(r"[A-Za-z0-9_-]{" + str(length) + "}", keys[key]):
            raise ValueError("Invalid subscription key")
    return {"endpoint": endpoint, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}}


def unread_completions(rows):
    return {
        f'{terminal_target(row)}/{row["review"]}': terminal_target(row)
        for row in rows
        if row["unread"] and not row["failed"] and row["pane_pid"] and row.get("review")
    }


class AttentionPush:
    def __init__(self, args):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from pywebpush import WebPushException, webpush
        from requests import Session

        class NoRedirectSession(Session):
            def post(self, url, **kwargs):
                return super().post(url, **dict(kwargs, allow_redirects=False))

        self.send = webpush
        self.error = WebPushException
        self.ec = ec
        self.session = NoRedirectSession()
        self.session.trust_env = False
        self.origin = args.origin
        identity = hashlib.sha256(args.origin.encode()).hexdigest()[:16]
        directory = Path(args.push_state).expanduser() / identity
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.key = directory / "vapid.pem"
        if not self.key.exists():
            private = ec.generate_private_key(ec.SECP256R1())
            save_private(self.key, private.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
            ))
        private = serialization.load_pem_private_key(self.key.read_bytes(), password=None)
        public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.public = base64.urlsafe_b64encode(public).decode().rstrip("=")
        self.file = directory / "subscriptions.json"
        self.owner = directory / "watch.lock"
        self.lock = Lock()
        self.retry_at = {}
        self.testing = set()

    def subscriptions(self):
        if not self.file.is_file():
            return {}
        return json.loads(self.file.read_bytes())

    def update(self, payload):
        subscription = valid_subscription(payload["subscription"])
        endpoint = subscription["endpoint"]
        public = base64.urlsafe_b64decode(subscription["keys"]["p256dh"] + "=")
        self.ec.EllipticCurvePublicKey.from_encoded_point(self.ec.SECP256R1(), public)
        with self.lock:
            current = self.subscriptions()
            if payload["enabled"] is False:
                current.pop(endpoint, None)
            elif payload["enabled"] is True and (endpoint in current or len(current) < 8):
                old = current.get(endpoint, {})
                current[endpoint] = dict(old, **subscription) if old.get("keys") == subscription["keys"] else subscription
            else:
                raise ValueError("Invalid subscription request or device limit reached")
            save_private(self.file, json.dumps(current).encode())

    def device(self, subscription):
        subscription = valid_subscription(subscription)
        with self.lock:
            item = self.subscriptions().get(subscription["endpoint"])
        if item and item["keys"] == subscription["keys"]:
            return item
        return None

    def status(self, subscription):
        item = self.device(subscription)
        return {
            "registered": bool(item),
            "acceptedAt": item.get("accepted_at") if item else None,
            "favoriteCompletions": bool(item and item.get("favorite_completions")),
        }

    def settings(self, payload, args, env):
        subscription = valid_subscription(payload["subscription"])
        enabled = payload["favoriteCompletions"]
        if type(enabled) is not bool:
            raise ValueError("Invalid completion preference")
        item = self.device(subscription)
        if not item:
            raise ValueError("Unregistered device")
        if enabled == bool(item.get("favorite_completions")):
            return self.status(subscription)
        baseline = []
        if enabled:
            rows = read_lanes(args.workspace, args.root, args.exact_root, env)
            baseline = list(unread_completions(rows))
        with self.lock:
            current = self.subscriptions()
            stored = current.get(subscription["endpoint"])
            if not stored or stored["keys"] != subscription["keys"]:
                raise ValueError("Unregistered device")
            if enabled != bool(stored.get("favorite_completions")):
                stored["favorite_completions"] = enabled
                stored["completion_revision"] = secrets.token_urlsafe(12)
                stored["completions"] = baseline
                save_private(self.file, json.dumps(current).encode())
        return self.status(subscription)

    def test(self, subscription):
        subscription = valid_subscription(subscription)
        endpoint = subscription["endpoint"]
        with self.lock:
            item = self.subscriptions().get(endpoint)
            if not item or item["keys"] != subscription["keys"]:
                return "unregistered"
            if endpoint in self.testing or time.time() - item.get("test_at", 0) < 12:
                return "wait"
            self.testing.add(endpoint)
        try:
            return self.deliver(item, "/?alerts=1", kind="test")
        finally:
            with self.lock:
                self.testing.discard(endpoint)

    def deliver(self, item, path, requests=(), *, kind="attention"):
        def same_completion_preference(current):
            return current.get("favorite_completions") and current.get("completion_revision") == item.get("completion_revision")

        with self.lock:
            current = self.subscriptions().get(item["endpoint"])
            if not current or current["keys"] != item["keys"]:
                return "skipped"
            if kind == "completion" and not same_completion_preference(current):
                return "skipped"
        title, body = {
            "test": ("Pitwall test", "The Mac sent a test alert."),
            "attention": ("Pitwall", "An agent needs your attention."),
            "completion": ("Pitwall", "A favorite lane has a result to review."),
        }[kind]
        tag = f"pitwall-{kind}"
        data = json.dumps({
            "path": path, "title": title, "body": body, "tag": tag, "web_push": 8030,
            "notification": {"title": title, "body": body, "tag": tag, "navigate": self.origin + path},
        })
        try:
            response = self.send(item, data, vapid_private_key=str(self.key), vapid_claims={"sub": self.origin},
                                 ttl=120, timeout=4, requests_session=self.session)
            result = "accepted" if response.status_code in (200, 201, 202) else "unavailable"
        except self.error as err:
            expired = err.response is not None and err.response.status_code in (404, 410)
            result = "expired" if expired else "unavailable"
        except OSError:
            result = "unavailable"
        with self.lock:
            current = self.subscriptions()
            stored = current.get(item["endpoint"])
            if stored and stored["keys"] == item["keys"]:
                if result == "accepted":
                    stored["accepted_at"] = int(time.time())
                    if kind == "test":
                        stored["test_at"] = stored["accepted_at"]
                    elif kind == "completion":
                        if same_completion_preference(stored):
                            stored["completions"] = requests
                    else:
                        stored["requests"] = (stored.get("requests", []) + list(requests))[-256:]
                    save_private(self.file, json.dumps(current).encode())
                elif result == "expired":
                    current.pop(item["endpoint"])
                    save_private(self.file, json.dumps(current).encode())
        return result

    def watch_once(self, args, env):
        with self.lock:
            subscriptions = self.subscriptions()
        if not subscriptions:
            return
        rows = read_lanes(args.workspace, args.root, args.exact_root, env)
        waiting = {}
        for row in rows:
            if row["display_state"] == "asking" and row["pane_pid"]:
                target = terminal_target(row)
                waiting[f'{target}/{request_revision(row)}'] = target
        completions = {}
        favorite_completions = {}
        if any(item.get("favorite_completions") for item in subscriptions.values()):
            completions = unread_completions(rows)
            favorites = {terminal_target(row) for row in rows if row["favorite"]}
            favorite_completions = {key: target for key, target in completions.items() if target in favorites}
        now = time.monotonic()
        for endpoint, item in subscriptions.items():
            kind = "attention"
            candidates = waiting
            pending = sorted(waiting.keys() - set(item.get("requests", [])))
            receipts = pending
            query = {"filter": "attention"}
            if not pending and item.get("favorite_completions"):
                kind = "completion"
                candidates = favorite_completions
                seen = set(item.get("completions", []))
                pending = sorted(favorite_completions.keys() - seen)
                receipts = sorted((seen & completions.keys()) | set(pending))
                query = {"filter": "review", "mode": "preview"}
            retry_key = (endpoint, kind)
            if not pending or now < self.retry_at.get(retry_key, 0):
                continue
            if len(pending) == 1:
                query["lane"] = candidates[pending[0]]
                revision_key = "request" if kind == "attention" else "review"
                query[revision_key] = pending[0].rsplit("/", 1)[-1]
            if self.deliver(item, "/?" + urlencode(query), receipts, kind=kind) == "unavailable":
                self.retry_at[retry_key] = now + 60
            else:
                self.retry_at.pop(retry_key, None)

    def watch(self, args, env):
        with self.owner.open("a") as owner:
            flock(owner, LOCK_EX)
            while True:
                try:
                    self.watch_once(args, env)
                except SNAPSHOT_ERRORS:
                    pass
                time.sleep(4)


class MobileHTTPServer(ThreadingHTTPServer):
    # Tailscale fans out a browser's HTTP/2 requests to separate loopback connections.
    request_queue_size = 128


def serve(args, env):
    assets = {route: ((ROOT / "mobile" / file).read_bytes(), mime) for route, (file, mime) in ASSETS.items()}
    try:
        viewer = viewer_parts(load_projection_viewer(review_projection_directory(env) / "viewer.html"))
    except (OSError, ValueError):
        viewer = None
    if viewer:
        sample, mime = assets["/projection-example.json"]
        sample = json.loads(sample)
        sample["projection"]["viewer"] = True
        assets["/projection-example.json"] = (json.dumps(sample).encode(), mime)
    ui_hash = hashlib.sha256()
    for route, (body, _) in sorted(assets.items()):
        ui_hash.update(route.encode())
        ui_hash.update(hashlib.sha256(body).digest())
    ui_build = ui_hash.hexdigest()[:16]
    index, mime = assets["/"]
    assets["/"] = (index.replace(b'content="__PITWALL_UI_BUILD__"', f'content="{ui_build}"'.encode(), 1), mime)
    control_token = secrets.token_urlsafe(32)
    terminal_slots = {False: BoundedSemaphore(4), True: BoundedSemaphore(4)}
    preview_reads = BoundedSemaphore(4)
    automatic_reviews = BoundedSemaphore(1)
    workspace_streams = BoundedSemaphore(8)
    workspace_reads = BoundedSemaphore(4)
    terminal_streams = {}
    streams_lock = Lock()
    workspace_lock = Lock()
    receipts = RequestReceipts(args, env) if args.control else None
    workspace_data = None
    workspace_read_at = float("-inf")
    workspace_epoch = secrets.token_hex(8)
    workspace_revision = 0
    push = AttentionPush(args) if args.push_state else None

    def control_owner(target):
        return next((stream for stream in terminal_streams.values() if stream.target == target and not stream.closed), None)

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *_):
            pass

        def headers_for(self, status, mime, length=None, *, policy=None, encoding=None):
            self.send_response(status)
            content_type = f"{mime}; charset=utf-8" if mime.startswith("text/") or mime == "application/json" else mime
            self.send_header("Content-Type", content_type)
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", policy or
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
            if encoding:
                self.send_header("Content-Encoding", encoding)
            self.end_headers()

        def reply(self, status, body, mime="text/plain", **headers):
            try:
                self.headers_for(status, mime, len(body), **headers)
                self.wfile.write(body)
            except (ConnectionError, TimeoutError):
                self.close_connection = True

        def workspace_snapshot(self, *, reuse=False):
            nonlocal workspace_data, workspace_read_at, workspace_revision
            with workspace_lock:
                # Nearby streams share a read. An explicit refresh always reads the selected source.
                if not reuse or time.monotonic() - workspace_read_at > 1.25:
                    previous = workspace_data
                    workspace_data = None
                    try:
                        result = snapshot(args, env)
                        result["push"] = push.public if push else None
                        if previous is None or any(previous[key] != value for key, value in result.items()
                                                   if key != "updatedAt"):
                            workspace_revision += 1
                        result.update(epoch=workspace_epoch, revision=workspace_revision, uiBuild=ui_build)
                        workspace_data = result
                    finally:
                        workspace_read_at = time.monotonic()
                if workspace_data is None:
                    raise ValueError("Workspace unavailable")
                return workspace_data

        def stream(self, read, interval, terminal=None, *, heartbeat=None):
            self.connection.settimeout(5)
            self.close_connection = True
            previous = None
            last_frame = float("-inf")
            workspace = heartbeat == "workspace"
            peer = poll()
            peer.register(self.connection, POLLIN)
            try:
                self.headers_for(200, "text/event-stream")
                end = time.monotonic() + 30
                while (not terminal.closed if terminal else time.monotonic() < end):
                    if peer.poll(0):
                        return
                    sample = read()
                    # Sampling advances updatedAt even while workspace contents stay unchanged.
                    version = sample["revision"] if workspace else json.dumps(sample)
                    changed = version != previous
                    if changed:
                        message = json.dumps(sample) if workspace else version
                        self.wfile.write(f"data: {message}\n\n".encode())
                        previous = version
                        last_frame = time.monotonic()
                    elif workspace:
                        timing = json.dumps([sample["revision"], sample["updatedAt"]])
                        self.wfile.write(f"event: heartbeat\ndata: {timing}\n\n".encode())
                    elif heartbeat == "terminal":
                        now = time.monotonic()
                        if now - last_frame >= 3:
                            self.wfile.write(b"event: heartbeat\ndata: {}\n\n")
                            last_frame = now
                    else:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    if terminal:
                        terminal.wake.wait(interval if changed else 0.75)
                        terminal.wake.clear()
                    # The client sends nothing after the event-stream request.
                    elif peer.poll(int(interval * 1000)):
                        return
                event = b"revoked" if terminal else b"reconnect"
                self.wfile.write(b"event: " + event + b"\ndata: {}\n\n")
                self.wfile.flush()
            except SNAPSHOT_ERRORS:
                pass

        def authorized(self):
            logins = self.headers.get_all("Tailscale-User-Login") or []
            if logins != ([args.tailscale_user] if args.tailscale_user else []):
                self.reply(403, b"Access denied.")
                return False
            if not args.tailscale_user:
                port = self.server.server_port
                if self.headers.get_all("Host") not in ([f"127.0.0.1:{port}"], [f"localhost:{port}"]):
                    self.reply(403, b"Access denied.")
                    return False
            return True

        def review_viewer(self, query):
            before, sample, after = viewer
            document = sample
            if query != "example=projection":
                params = parse_qs(query, keep_blank_values=True)
                values = [params.get(key, [""]) for key in ("lane", "result", "conversation", "comparison", "repository")]
                if any(len(value) != 1 for value in values):
                    self.reply(400, b"Invalid comparison.")
                    return
                target, revision, conversation, identity, repository = (value[0] for value in values)
                if (not TARGET.fullmatch(target) or not REVIEW_REVISION.fullmatch(revision)
                        or (conversation and not RECOVERY_KEY.fullmatch(conversation)) or not RECOVERY_KEY.fullmatch(identity)
                        or (repository and not RECOVERY_KEY.fullmatch(repository))):
                    self.reply(400, b"Invalid comparison.")
                    return
                row = scoped_result(args, env, target, revision, conversation)
                if repository:
                    review_repository(row, env, repository)
                attached = read_review_projection(env, row, target, revision, conversation, repository)
                if not attached or attached["id"] != identity:
                    attached = read_review_projection(env, row, target, revision, conversation, repository, automatic=True)
                if not attached or attached["id"] != identity or not attached.get("document"):
                    self.reply(404, b"Comparison unavailable.")
                    return
                document = attached["document"].encode("ascii")
                if not re.fullmatch(rb"[A-Za-z0-9+/=]+", document):
                    raise ValueError("Invalid comparison data")
            html = before + document + after
            accepts = self.headers.get("Accept-Encoding", "").replace(" ", "").split(",")
            if "gzip" in accepts:
                self.reply(200, gzip.compress(html, compresslevel=1), "text/html", policy=VIEWER_POLICY, encoding="gzip")
            else:
                self.reply(200, html, "text/html", policy=VIEWER_POLICY)

        def do_GET(self):
            if not self.authorized():
                return
            try:
                url = urlsplit(self.path)
            except ValueError:
                self.reply(400, b"Invalid request.")
                return
            if url.path.startswith("/api/") and self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
                self.reply(403, b"Access denied.")
                return
            if url.path in assets:
                body, mime = assets[url.path]
                self.reply(200, body, mime)
            elif self.path == "/api/health":
                if getattr(args, "codex_socket", None):
                    try:
                        self.workspace_snapshot(reuse=True)
                        health = "ready"
                    except SNAPSHOT_ERRORS:
                        health = "codex-unavailable"
                else:
                    health = workspace_health(env)
                    if getattr(args, "pty", None) and health != "ready":
                        try:
                            self.workspace_snapshot(reuse=True)
                        except SNAPSHOT_ERRORS:
                            pass
                        else:
                            health = "ready"
                self.reply(200 if health == "ready" else 503, json.dumps({"workspace": health}).encode(),
                           "application/json")
            elif url.path == "/api/snapshot" and url.query in ("", "recent=1"):
                if not workspace_reads.acquire(blocking=False):
                    self.reply(429, b"Too many workspace reads.")
                    return
                try:
                    result = self.workspace_snapshot(reuse=bool(url.query))
                except SNAPSHOT_ERRORS:
                    health = "codex-unavailable" if getattr(args, "codex_socket", None) else workspace_health(env)
                    result = {"error": "Workspace unavailable.", "workspaceStatus": health, "uiBuild": ui_build}
                    self.reply(503, json.dumps(result).encode(), "application/json")
                else:
                    self.reply(200, json.dumps(result).encode(), "application/json")
                finally:
                    workspace_reads.release()
            elif url.path == "/api/events" and url.query in ("", "heartbeat=1"):
                if not workspace_streams.acquire(blocking=False):
                    self.reply(429, b"Too many workspace streams.")
                    return
                try:
                    self.stream(lambda: self.workspace_snapshot(reuse=True), 3,
                                heartbeat="workspace" if url.query else None)
                finally:
                    workspace_streams.release()
            elif bookmarks_enabled(args) and self.path == "/api/bookmarks":
                try:
                    names = read_command([str(ROOT / "bin/pitwall"), "bookmark", "list"], env).splitlines()
                except SNAPSHOT_ERRORS:
                    self.reply(503, b"Bookmarks unavailable.")
                else:
                    self.reply(200, json.dumps(names).encode(), "application/json")
            elif args.control and self.path == "/api/recovery":
                try:
                    rows = [entry[0] for entry in saved_lanes(args, env, control_token)]
                except SNAPSHOT_ERRORS:
                    self.reply(503, b"Saved lanes unavailable.")
                else:
                    self.reply(200, json.dumps(rows).encode(), "application/json")
            elif args.control and url.path == "/api/recovery/progress":
                key = parse_qs(url.query, keep_blank_values=True).get("key", [])
                if len(key) != 1 or not RECOVERY_KEY.fullmatch(key[0]):
                    self.reply(400, b"Invalid saved lane.")
                    return
                try:
                    result = recovery_progress(args, env, key[0])
                except SNAPSHOT_ERRORS:
                    self.reply(503, b"Saved lane status unavailable.")
                else:
                    self.reply(200, json.dumps(result).encode(), "application/json")
            elif args.control and self.path in ("/api/launch", "/api/agents"):
                try:
                    pty = getattr(args, "pty", None)
                    try:
                        agents = agent_choices(discover_agents(env))
                    except (OSError, subprocess.SubprocessError):
                        if self.path != "/api/launch" or not pty:
                            raise
                        agents = []
                    result = {"agents": agents}
                    if self.path == "/api/launch":
                        if pty:
                            result["localAgents"] = agent_choices({"codex": pty.agent(env)}) if pty.agent(env) else []
                        result["projects"] = [row[0] for row in launch_projects(args, env).values()]
                except SNAPSHOT_ERRORS:
                    self.reply(503, b"Agent discovery unavailable.")
                else:
                    self.reply(200, json.dumps(result).encode(), "application/json")
            elif args.control and url.path == "/api/launch/progress":
                request = parse_qs(url.query, keep_blank_values=True).get("request", [])
                if len(request) != 1 or not REQUEST_ID.fullmatch(request[0]):
                    self.reply(400, b"Invalid start request.")
                    return
                try:
                    result = launch_progress(args, env, request[0])
                except SNAPSHOT_ERRORS:
                    self.reply(503, b"Start progress unavailable.")
                else:
                    self.reply(200, json.dumps(result).encode(), "application/json")
            elif (args.control or push) and self.path == "/api/control":
                self.reply(200, json.dumps({"token": control_token}).encode(), "application/json")
            elif viewer and url.path == "/api/review/viewer" and (args.terminal or url.query == "example=projection"):
                if not preview_reads.acquire(blocking=False):
                    self.reply(429, b"Too many open previews.")
                    return
                try:
                    self.review_viewer(url.query)
                except SNAPSHOT_ERRORS:
                    self.reply(409, b"This comparison is no longer available.")
                finally:
                    preview_reads.release()
            elif args.terminal and url.path == "/api/review":
                params = parse_qs(url.query, keep_blank_values=True)
                target, revision, conversation = (params.get(key, [""]) for key in ("lane", "result", "conversation"))
                file = params.get("file", [None])
                comparison = params.get("comparison", [""])
                repository = params.get("repository", [""])
                automatic = params.get("automatic", [])
                if (automatic not in ([], ["1"]) or (automatic and file != [None])
                        or any(len(value) != 1 for value in (target, revision, conversation, file, comparison, repository))
                        or (repository[0] and not RECOVERY_KEY.fullmatch(repository[0]))
                        or (comparison[0] and (file[0] is None or not RECOVERY_KEY.fullmatch(comparison[0])))
                        or (file[0] is not None and not 1 <= len(file[0]) <= 500)
                        or not TARGET.fullmatch(target[0]) or not REVIEW_REVISION.fullmatch(revision[0])
                        or (conversation[0] and not RECOVERY_KEY.fullmatch(conversation[0]))):
                    self.reply(400, b"Invalid result.")
                    return
                readers = automatic_reviews if automatic else preview_reads
                if not readers.acquire(blocking=False):
                    self.reply(429, b"Too many open previews.")
                    return
                try:
                    evidence = result_evidence(args, env, target[0], revision[0], conversation[0], file[0],
                                               comparison[0], repository[0], bool(automatic))
                    if "projection" in evidence and not viewer:
                        evidence["projection"]["viewer"] = False
                    self.reply(200, json.dumps(evidence).encode(), "application/json")
                except SNAPSHOT_ERRORS:
                    self.reply(409, b"This result has changed or is no longer available.")
                finally:
                    readers.release()
            elif args.terminal and url.path in ("/api/terminal", "/api/terminal/frame", "/api/terminal/preview"):
                params = parse_qs(url.query, keep_blank_values=True)
                target = params.get("lane", [""])
                if len(target) != 1 or not TARGET.fullmatch(target[0]):
                    self.reply(400, b"Invalid terminal.")
                    return
                interactive = url.path == "/api/terminal/frame"
                conversation = params.get("conversation", [None])
                request = params.get("request", [None])
                if (len(conversation) != 1 or (conversation[0] and not RECOVERY_KEY.fullmatch(conversation[0]))
                        or len(request) != 1 or (request[0] is not None and not REQUEST_REVISION.fullmatch(request[0]))):
                    self.reply(400, b"Invalid terminal identity.")
                    return
                heartbeat = "terminal" if params.get("heartbeat") == ["1"] else None
                preview = url.path == "/api/terminal/preview"
                slots = preview_reads if preview else terminal_slots[interactive]
                if interactive and not args.control:
                    self.reply(404, b"Not found.")
                elif slots.acquire(blocking=False):
                    try:
                        if interactive:
                            self.interactive_terminal(target[0], conversation[0] or "", request[0], heartbeat=heartbeat)
                        else:
                            read = terminal_reader(args, env, target[0], terminal_update,
                                                   conversation=conversation[0])
                            if preview:
                                try:
                                    result = read()
                                except SNAPSHOT_ERRORS:
                                    self.reply(404, b"Terminal unavailable.")
                                else:
                                    self.reply(200, json.dumps(result).encode(), "application/json")
                            else:
                                self.stream(read, 1, heartbeat=heartbeat)
                    finally:
                        slots.release()
                else:
                    self.reply(429, b"Too many open terminals.")
            else:
                self.reply(404, b"Not found.")

        def interactive_terminal(self, target, conversation, request, *, heartbeat=None):
            try:
                row = scoped_lane(args, env, target, conversation)
                if request is not None and (row["state"] != "asking" or request_revision(row) != request):
                    raise ValueError("Request changed")
            except SNAPSHOT_ERRORS:
                self.reply(404, b"Terminal unavailable.")
                return
            terminal = TerminalStream(target, conversation_id(row), request)
            with streams_lock:
                owner = control_owner(target)
                if owner is not None and owner.conversation != terminal.conversation:
                    owner.close()
                    owner = None
                if owner is None:
                    terminal_streams[terminal.token] = terminal
            if owner is not None:
                self.connection.settimeout(4)
                self.close_connection = True
                self.reply(200, b"event: busy\ndata: {}\n\n", "text/event-stream")
                return
            local = row.get("backend") == "pty"
            attached = False
            try:
                if local:
                    try:
                        acquired = args.pty.action(row, "attach", stream=terminal.token, request=request)
                    except SNAPSHOT_ERRORS:
                        self.reply(404, b"Terminal unavailable.")
                        return
                    if acquired.get("busy"):
                        self.close_connection = True
                        self.reply(200, b"event: busy\ndata: {}\n\n", "text/event-stream")
                        return
                    attached = True

                def capture(args, env, row):
                    return terminal_frame(args, env, row, request=request, stream=terminal.token)

                read = terminal_reader(args, env, target, capture, row)
                self.stream(lambda: dict(read(), stream=terminal.token), 0.25, terminal, heartbeat=heartbeat)
            finally:
                terminal.close()
                if attached:
                    try:
                        args.pty.action(row, "detach", stream=terminal.token)
                    except SNAPSHOT_ERRORS:
                        pass
                with streams_lock:
                    terminal_streams.pop(terminal.token, None)

        def recorded_request(self, request, identity, run):
            if request is None:
                status = request_result(run)
                self.reply(status, REQUEST_RESULTS[identity[0]][status])
                return
            if not REQUEST_ID.fullmatch(request):
                raise ValueError("Invalid receipt request")
            self.reply(*receipts.submit(request, identity, run))

        def do_POST(self):
            if not self.authorized():
                return
            literal = self.path == "/api/terminal/text"
            is_input = args.control and (literal or self.path == "/api/terminal/input")
            is_resize = args.control and self.path == "/api/terminal/resize"
            is_release = args.control and self.path == "/api/terminal/release"
            is_review = args.control and self.path == "/api/lane/review"
            is_result_review = args.control and self.path == "/api/lane/complete-review"
            is_projection = args.control and self.path == "/api/lane/review-projection"
            is_favorite = args.control and self.path == "/api/lane/favorite"
            is_takeover = args.control and self.path == "/api/lane/takeover"
            is_restore = args.control and self.path == "/api/lane/restore"
            is_resume_pty = args.control and getattr(args, "pty", None) and self.path == "/api/lane/resume-local"
            is_bookmark = bookmarks_enabled(args) and self.path == "/api/lane/bookmark"
            is_start = args.control and self.path == "/api/lane/start"
            is_request_status = args.control and self.path == "/api/lane/request-status"
            push_route = push and self.path in ("/api/push/subscription", "/api/push/status",
                                                "/api/push/test", "/api/push/settings")
            if not (is_input or is_resize or is_resume_pty or is_release or is_review or is_result_review or is_favorite or is_takeover or is_restore or is_start
                    or is_bookmark or is_request_status or is_projection or push_route):
                self.reply(404, b"Not found.")
                return
            origin = args.origin or f'http://{self.headers["Host"]}'
            tokens = self.headers.get_all("X-Pitwall-Control") or []
            if (self.headers.get_all("Origin") != [origin] or len(tokens) != 1
                    or not hmac.compare_digest(tokens[0].encode("latin-1"), control_token.encode())):
                self.reply(403, b"Access denied.")
                return
            try:
                self.connection.settimeout(4)
                lengths = self.headers.get_all("Content-Length") or []
                if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,7}", lengths[0])
                        or self.headers.get_all("Transfer-Encoding")
                        or self.headers.get_all("Content-Type") != ["application/json"]):
                    raise ValueError("Invalid request")
                length = int(lengths[0])
                if is_projection and length > PROJECTION_LIMIT + 1024:
                    self.reply(413, b"Request is too large.")
                    return
                # The launch prompt can contain JSON-escaped control characters and Unicode.
                limit = 6 * PROMPT_LIMIT + 1024 if is_start else 8192
                if length <= 0 or (not is_projection and length > limit):
                    raise ValueError("Invalid body length")
                payload = json.loads(self.rfile.read(length))
                if is_bookmark:
                    try:
                        message = bookmark_action(args, env, payload)
                    except SNAPSHOT_ERRORS + (IndexError,):
                        self.reply(409, b"Could not confirm the bookmark action.")
                    else:
                        self.reply(200, json.dumps({"message": message}).encode(), "application/json")
                    return
                if push_route:
                    if self.path == "/api/push/subscription":
                        push.update(payload)
                        self.reply(204, b"")
                    else:
                        subscription = payload["subscription"]
                        if self.path.endswith("/test"):
                            delivery = push.test(subscription)
                            result = dict(push.status(subscription), delivery=delivery)
                        elif self.path.endswith("/settings"):
                            result = push.settings(payload, args, env)
                        else:
                            result = push.status(subscription)
                        self.reply(200, json.dumps(result).encode(), "application/json")
                    return
                if is_request_status:
                    request, kind = payload["request"], payload.get("kind")
                    if not REQUEST_ID.fullmatch(request) or (kind is not None and kind not in REQUEST_RESULTS):
                        raise ValueError("Invalid receipt request")
                    self.reply(*receipts.lookup(request, kind))
                    return
                if is_restore:
                    choice = payload["saved"]
                    if not RECOVERY_KEY.fullmatch(choice):
                        raise ValueError("Invalid saved lane")
                    self.recorded_request(payload.get("request"), ("restore", choice),
                                       lambda: resume_agent(args, env, choice, control_token))
                    return
                if is_start and "project" in payload:
                    project, agent, request = payload["project"], payload["agent"], payload["request"]
                    backend = payload.get("backend", "tmux")
                    if not RECOVERY_KEY.fullmatch(project) or agent not in AGENTS or not request or backend not in ("tmux", "pty"):
                        raise ValueError("Invalid project or agent")
                    prompt = payload.get("prompt", "")
                    if not isinstance(prompt, str) or len(prompt) > PROMPT_LIMIT or "\0" in prompt or (prompt and backend != "pty"):
                        raise ValueError("Invalid launch prompt")
                    prompt_bytes = prompt.encode("utf-8")
                    identity = ("start", project, agent) if backend == "tmux" else ("start", backend, project, agent)
                    if prompt:
                        identity += (hashlib.sha256(prompt_bytes).hexdigest(),)
                    self.recorded_request(request, identity, lambda: start_project(args, env, project, agent, request, backend, prompt))
                    return
                target = payload["lane"]
                if not TARGET.fullmatch(target):
                    raise ValueError("Invalid lane")
                conversation = payload.get("conversation", "")
                if conversation != "" and not RECOVERY_KEY.fullmatch(conversation):
                    raise ValueError("Invalid conversation")
                if is_resume_pty:
                    if not PTY_TARGET.fullmatch(target) or not conversation or not REQUEST_ID.fullmatch(payload["request"]):
                        raise ValueError("Invalid local conversation")
                    self.recorded_request(payload["request"], ("restore", "pty", target, conversation),
                                          lambda: resume_pty(args, env, target, conversation, payload["request"]))
                    return
                if is_resize:
                    stream, cols, rows = payload["stream"], payload["cols"], payload["rows"]
                    if (not STREAM_TOKEN.fullmatch(stream) or type(cols) is not int or type(rows) is not int
                            or not 24 <= cols <= 180 or not 8 <= rows <= 64):
                        raise ValueError("Invalid terminal size")
                    with streams_lock:
                        terminal = terminal_streams.get(stream)
                    try:
                        if terminal is None or terminal.target != target:
                            raise ValueError("Terminal stream is not current")
                        terminal.resize(args, env, cols, rows)
                    except SNAPSHOT_ERRORS:
                        self.reply(409, b"Terminal control is no longer current.")
                    else:
                        self.reply(204, b"")
                    return
                if is_start:
                    agent, request = payload["agent"], payload["request"]
                    if agent not in AGENTS or request is None:
                        raise ValueError("Invalid agent")
                    self.recorded_request(request, ("start", target, agent, conversation),
                                          lambda: start_agent(args, env, target, agent, conversation))
                    return
                if is_takeover:
                    try:
                        row = scoped_lane(args, env, target, conversation)
                        if row.get("backend") == "pty":
                            args.pty.action(row, "takeover")
                    except SNAPSHOT_ERRORS:
                        self.reply(409, b"This lane is no longer available.")
                        return
                    with streams_lock:
                        owner = control_owner(target)
                    if owner is not None and owner.conversation == conversation_id(row):
                        owner.close()
                    self.reply(204, b"")
                    return
                if is_release:
                    stream = payload["stream"]
                    if not STREAM_TOKEN.fullmatch(stream):
                        raise ValueError("Invalid terminal stream")
                    with streams_lock:
                        owner = terminal_streams.get(stream)
                    if owner is not None and owner.target == target:
                        owner.close()
                    self.reply(204, b"")
                    return
                if is_review:
                    revision = payload["review"]
                    if not REVIEW_REVISION.fullmatch(revision):
                        raise ValueError("Invalid review")
                    try:
                        mark_read(args, env, target, revision, conversation)
                    except SNAPSHOT_ERRORS:
                        self.reply(409, b"This result has changed or is no longer available.")
                    else:
                        self.reply(204, b"")
                    return
                if is_projection or is_result_review:
                    revision, conversation = payload["result"], payload["conversation"]
                    if not REVIEW_REVISION.fullmatch(revision) or (conversation != "" and not RECOVERY_KEY.fullmatch(conversation)):
                        raise ValueError("Invalid result")
                    try:
                        if is_projection:
                            if not preview_reads.acquire(blocking=False):
                                self.reply(429, b"Too many open previews.")
                                return
                            try:
                                repository = payload.get("repository", "")
                                if not isinstance(repository, str) or (repository and not RECOVERY_KEY.fullmatch(repository)):
                                    raise ValueError("Invalid repository.")
                                save_review_projection(args, env, target, revision, conversation, payload["document"], repository)
                            finally:
                                preview_reads.release()
                        else:
                            complete_result_review(args, env, target, revision, conversation)
                    except SNAPSHOT_ERRORS as error:
                        if is_projection and isinstance(error, ValueError):
                            self.reply(409, json.dumps({"error": str(error)}).encode(), "application/json")
                        else:
                            self.reply(409, b"This result has changed or is no longer available.")
                    else:
                        self.reply(204, b"")
                    return
                if is_favorite:
                    favorite = payload["favorite"]
                    if type(favorite) is not bool:
                        raise ValueError("Invalid favorite")
                    try:
                        set_favorite(args, env, target, favorite, conversation)
                    except SNAPSHOT_ERRORS:
                        self.reply(409, b"This lane is no longer available.")
                    else:
                        self.reply(204, b"")
                    return
                text = payload["input"]
                request = payload.get("request") if literal else None
                if request is not None and not REQUEST_ID.fullmatch(request):
                    raise ValueError("Invalid text request")
                stream, sequence = payload["stream"], payload["sequence"]
                if (not STREAM_TOKEN.fullmatch(stream) or type(sequence) is not int
                        or not 1 <= sequence <= 2**32):
                    raise ValueError("Invalid input")
                data, bracketed = input_bytes(text, literal)
            except SNAPSHOT_ERRORS + (AttributeError, RecursionError):
                self.reply(400, b"Invalid request.")
                return
            def send_input():
                with streams_lock:
                    terminal = terminal_streams.get(stream)
                if terminal is None or terminal.target != target:
                    raise ValueError("Terminal stream is not current")
                terminal.send(sequence, args, env, data, bracketed, recorded=request is not None)

            if request is not None:
                # The receipt binds to the stream sequence without retaining the inserted text.
                self.recorded_request(request, ("text", target, stream, sequence), send_input)
                return
            try:
                send_input()
            except SNAPSHOT_ERRORS:
                self.reply(409, b"Terminal unavailable. Reopen it before sending more input.")
                return
            self.reply(204, b"")

    with MobileHTTPServer(("127.0.0.1", args.port), Handler) as server:
        if push:
            Thread(target=push.watch, args=(args, env), daemon=True).start()
        print(f"Pitwall mobile: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


def check_private_serve(args, env):
    try:
        config = json.loads(read_command(["tailscale", "serve", "status", "--json"], env))
        web = config.get("Web") or {}
        tcp = config.get("TCP") or {}
        funnel = config.get("AllowFunnel") or {}
        loopback = {f"http://{host}:{args.port}{suffix}" for host in ("127.0.0.1", "localhost") for suffix in ("", "/")}
        routes = set()
        for origin, entry in web.items():
            handlers = entry.get("Handlers") or {}
            if any(handler.get("Proxy") in loopback for handler in handlers.values()) and funnel.get(origin):
                raise ValueError("Tailscale Funnel exposes this loopback port. Use private Serve.")
            if handlers.get("/", {}).get("Proxy") in loopback and tcp.get(origin.rpartition(":")[-1], {}).get("HTTPS"):
                routes.add(origin)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, AttributeError, TypeError):
        raise ValueError("Could not read Tailscale Serve configuration.") from None
    if args.origin:
        expected = urlsplit(args.origin)
        if f"{expected.hostname}:{expected.port or 443}" not in routes:
            raise ValueError("No matching HTTPS Serve route. Check --origin and the loopback port.")
    elif not routes:
        raise ValueError("No private HTTPS Serve route points to this loopback port.")


def check_mobile(args, env):
    try:
        visible = snapshot(args, env)
    except SNAPSHOT_ERRORS:
        if getattr(args, "codex_socket", None):
            raise ValueError("Could not read scoped Codex sessions. Check the App Server socket and project scope.") from None
        raise ValueError("Could not read scoped lanes. Check the workspace and load Pitwall in this tmux server.") from None
    if args.tailscale_user:
        check_private_serve(args, env)
    if args.push_state:
        importlib.import_module("pywebpush")
    result = {
        "lanes": len(visible["lanes"]),
        "terminal": "control" if args.control else "read-only" if args.terminal else "off",
        "alerts": bool(args.push_state),
        "port": args.port,
        "transport": "private-serve" if args.tailscale_user else "loopback",
    }
    if args.json:
        print(json.dumps(result))
    else:
        print(f'{result["lanes"]} lanes in scope. Terminal mode: {result["terminal"]}.')
        print("Private HTTPS Serve route verified." if args.tailscale_user else "Loopback configuration verified.")
        if args.push_state:
            print("Web Push dependencies available.")


def mobile_service(args, env, tmux_socket=None):
    if sys.platform != "darwin":
        raise ValueError("The user service is available on macOS.")
    home = Path.home()
    plist = home / "Library" / "LaunchAgents" / f"{SERVICE_LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    target = f"{domain}/{SERVICE_LABEL}"
    status = subprocess.run(["launchctl", "print", target], capture_output=True, text=True, timeout=5)

    def report():
        if status.returncode == 0:
            match = re.search(r"^\s*state = (.+)$", status.stdout, re.M)
            print(f"Pitwall mobile service: {match[1] if match else 'loaded'}")
        else:
            print("Pitwall mobile service: " + ("installed, stopped" if plist.is_file() else "not installed"))

    if args.service == "status":
        report()
        return
    if plist.exists():
        if not plist.is_file() or plist.is_symlink() or plistlib.loads(plist.read_bytes()).get("Label") != SERVICE_LABEL:
            raise ValueError("Existing LaunchAgent does not match Pitwall.")
        if args.service == "uninstall":
            if status.returncode == 0:
                read_command(["launchctl", "bootout", target], env)
            plist.unlink()
            print("Pitwall mobile service removed.")
        elif status.returncode == 0:
            report()
        else:
            read_command(["launchctl", "bootstrap", domain, str(plist)], env)
            print("Pitwall mobile service loaded from the existing configuration.")
        return
    if args.service == "uninstall":
        report()
        return
    if status.returncode == 0 or args.port == 0:
        raise ValueError("Install requires a fixed port and an unused service label.")
    with socket.socket() as listener:
        listener.settimeout(1)
        if listener.connect_ex(("127.0.0.1", args.port)) == 0:
            raise ValueError("The loopback port is already in use.")
    check_mobile(args, env)
    state = Path(env.get("XDG_STATE_HOME", home / ".local" / "state")) / "pitwall"
    log = state / "mobile.log"
    state.mkdir(parents=True, exist_ok=True)
    if not log.exists():
        log.touch(mode=0o600)
    if not log.is_file() or log.is_symlink() or log.stat().st_mode & 0o077:
        raise ValueError("The mobile log must be a private regular file.")
    service_env = {name: env[name] for name in ("PATH", "HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME",
                                              "XDG_DATA_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR") if name in env}
    forwarded = ["--port", str(args.port)]
    if tmux_socket:
        forwarded.extend(("--socket", tmux_socket))
    if args.pty:
        forwarded.extend(("--pty-state", str(args.pty.directory), "--pty-host", str(args.pty.host)))
    for field in ("workspace", "tailscale_user", "origin", "push_state", "terminal", "control", "include_usage"):
        value = getattr(args, field)
        if value:
            forwarded.append("--" + field.replace("_", "-"))
            if value is not True:
                forwarded.append(value)
    for flag, roots in (("--root", args.root), ("--exact-root", args.exact_root)):
        for root in roots:
            forwarded.extend((flag, root))
    config = {
        "Label": SERVICE_LABEL, "ProgramArguments": [sys.executable, "-I", str(Path(__file__).resolve()), *forwarded],
        "WorkingDirectory": str(ROOT), "EnvironmentVariables": service_env,
        "KeepAlive": True, "ThrottleInterval": 30, "StandardOutPath": str(log), "StandardErrorPath": str(log),
    }
    plist.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    save_private(plist, plistlib.dumps(config))
    try:
        read_command(["launchctl", "bootstrap", domain, str(plist)], env)
    except (OSError, subprocess.SubprocessError):
        # A timed-out bootstrap may have reached launchd. Keep the definition for inspection.
        raise ValueError("Could not confirm launchd registration. Run mobile --service status.") from None
    print("Pitwall mobile service installed for the current macOS login.")


def main():
    parser = argparse.ArgumentParser(prog="pitwall mobile", description=__doc__)
    lifecycle = parser.add_mutually_exclusive_group()
    lifecycle.add_argument("--check", action="store_true",
                           help="check the selected tmux server and configuration without starting a server")
    lifecycle.add_argument("--service", choices=("status", "install", "uninstall"),
                           help="manage the macOS user service using these options")
    lifecycle.add_argument("--attach-projection", metavar="FILE", help="attach a Projections comparison to an exact live result")
    lifecycle.add_argument("--install-projection-viewer", metavar="FILE", help="install the supported Projections HTML viewer")
    parser.add_argument("--lane", help="terminal identifier from /api/snapshot")
    parser.add_argument("--result", help="result identifier from /api/snapshot")
    parser.add_argument("--conversation", default="", help="conversation identifier from /api/snapshot")
    parser.add_argument("--json", action="store_true", help="print the configuration check as JSON")
    parser.add_argument("--socket", help="use this exact tmux socket path")
    parser.add_argument("--pty-state", help="private state directory shared with the local terminal hosts")
    parser.add_argument("--pty-host", help="absolute path to the pitwall-pty executable")
    parser.add_argument("--codex-socket", help="serve a read-only workspace from this local Codex App Server socket")
    parser.add_argument("--workspace", help="limit to this exact tmux workspace")
    parser.add_argument("--root", action="append", default=[], help="absolute project directory (repeatable)")
    parser.add_argument("--exact-root", action="append", default=[], help="absolute working directory without descendants (repeatable)")
    parser.add_argument("--terminal", action="store_true", help="allow reading live output for visible agent lanes")
    parser.add_argument("--control", action="store_true", help="allow terminal input and lane actions (implies --terminal)")
    parser.add_argument("--origin", help="exact https://host[:port] for terminal input behind Tailscale Serve")
    parser.add_argument("--push-state", help="enable attention notifications, with keys and subscriptions stored here")
    parser.add_argument("--port", type=int, default=8765, help="loopback port (default: 8765)")
    parser.add_argument("--tailscale-user", help="require this exact Tailscale Serve login")
    parser.add_argument("--include-usage", action="store_true", help="include this server's cached account-wide limits")
    args = parser.parse_args()
    if bool(args.pty_host) != bool(args.pty_state):
        parser.error("--pty-host and --pty-state must be provided together.")
    if args.pty_state and (not args.control or args.codex_socket or not Path(args.pty_state).is_absolute()
                          or not Path(args.pty_host).is_absolute()):
        parser.error("Local terminals require --control and absolute paths for --pty-host and --pty-state.")
    args.pty = None
    if args.codex_socket is not None:
        if not Path(args.codex_socket).is_absolute() or not (args.root or args.exact_root):
            parser.error("--codex-socket requires an absolute socket path and --root or --exact-root.")
        if any((args.socket, args.workspace, args.terminal, args.control, args.include_usage, args.push_state,
                args.service, args.attach_projection, args.install_projection_viewer)):
            parser.error("--codex-socket serves a read-only workspace without tmux settings or service installation.")
    if args.json and not args.check:
        parser.error("--json requires --check.")
    if args.attach_projection:
        if (not TARGET.fullmatch(args.lane or "") or not REVIEW_REVISION.fullmatch(args.result or "")
                or (args.conversation and not RECOVERY_KEY.fullmatch(args.conversation))):
            parser.error("--attach-projection requires an exact --lane, --result and --conversation from the snapshot.")
    elif args.lane or args.result or args.conversation:
        parser.error("--lane, --result and --conversation require --attach-projection.")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535.")
    if args.socket is not None and (not Path(args.socket).is_absolute() or "," in args.socket):
        parser.error("--socket requires an absolute tmux socket path without commas.")
    if args.workspace is not None and not args.workspace.strip():
        parser.error("Provide an exact workspace name.")
    roots = args.root + args.exact_root
    if any(not Path(root).is_absolute() for root in roots):
        parser.error("Provide absolute project directories.")
    try:
        args.root = [str(Path(root).resolve(strict=True)) for root in args.root]
        args.exact_root = [str(Path(root).resolve(strict=True)) for root in args.exact_root]
    except (OSError, RuntimeError):
        parser.error("Project directories must resolve to an existing path.")
    if any(not Path(root).is_dir() for root in args.root + args.exact_root):
        parser.error("Provide project directories, not files.")
    if args.tailscale_user is not None and not args.tailscale_user.strip():
        parser.error("Provide an exact Tailscale login.")
    if args.origin and not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", args.origin):
        parser.error("--origin must be an HTTPS origin without a path.")
    if args.control and args.tailscale_user and not args.origin:
        parser.error("--control with --tailscale-user requires the exact HTTPS --origin.")
    if args.push_state and not (args.origin and args.tailscale_user):
        parser.error("--push-state requires --origin and --tailscale-user.")
    if args.control or args.push_state:
        args.terminal = True
    env = dict(os.environ, PITWALL_FEATURE_USAGE="off")
    try:
        if args.pty_state:
            host = Path(args.pty_host).resolve(strict=True)
            if not host.is_file() or not os.access(host, os.X_OK):
                raise ValueError("The local terminal host must be an executable file.")
            args.pty = PtyLanes(args.pty_state, host)
        if args.install_projection_viewer:
            raw = load_projection_viewer(Path(args.install_projection_viewer))
            path = review_projection_directory(env) / "viewer.html"
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            save_private(path, raw)
            print("Installed the Projections viewer. Restart the Pitwall web service to load it.")
            return
        if args.service in ("status", "uninstall"):
            mobile_service(args, env)
            return
        tmux_socket = None
        if args.codex_socket:
            importlib.import_module("websockets.sync.client")
        else:
            try:
                tmux_socket = args.socket or read_command(["tmux", "display-message", "-p", "#{socket_path}"], env).strip()
            except (OSError, subprocess.SubprocessError):
                if not args.pty:
                    raise
            if tmux_socket:
                if not tmux_socket.startswith("/") or "," in tmux_socket:
                    parser.error("Could not identify the tmux socket.")
                env["TMUX"] = f"{tmux_socket},0,0"
        if args.attach_projection:
            attach_projection(args, env)
        elif args.check:
            check_mobile(args, env)
        elif args.service == "install":
            mobile_service(args, env, tmux_socket)
        else:
            serve(args, env)
    except KeyboardInterrupt:
        pass
    except ImportError:
        if args.codex_socket:
            parser.exit(1, "pitwall mobile: install websockets in the Python environment to use --codex-socket.\n")
        parser.exit(1, "pitwall mobile: install pywebpush in the Python environment to use --push-state.\n")
    except ValueError as error:
        parser.exit(1, f"pitwall mobile: {error}\n")
    except (OSError, subprocess.SubprocessError):
        if args.service:
            parser.exit(1, "pitwall mobile: launchd operation failed. Run mobile --service status.\n")
        parser.exit(1, "pitwall mobile: could not read tmux or bind the loopback port.\n")


if __name__ == "__main__":
    main()
