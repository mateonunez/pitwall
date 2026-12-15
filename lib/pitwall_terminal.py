"""Standalone terminal client for an explicitly selected local PTY registry."""

import argparse
import codecs
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import curses
import os
from pathlib import Path
import secrets
import select
import subprocess
import sys
import termios
import time
import tty
import unicodedata
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from pitwall_pty import PtyLanes, safe_screen
from pitwall_sessions import local_inventory


def clean(text):
    return "".join(c if c.isprintable() else " " for c in text)


def render(frame):
    screen = safe_screen(frame["screen"])
    flags = "".join(f"\033[?{mode}{'h' if frame[key] else 'l'}"
                    for mode, key in ((25, "cursor"), (2004, "bracketedPaste"), (1, "cursorKeys")))
    sys.stdout.write(f"\033[?25l\033[0m\033[2J\033[H{screen}\033[0m\033[{frame['y']+1};{frame['x']+1}H{flags}")
    sys.stdout.flush()


def prefix_key():
    key = os.getenv("PITWALL_TERMINAL_PREFIX", "")
    if len(key) == 3 and key.startswith("C-") and "a" <= key[2] <= "z":
        return bytes([ord(key[2]) - 96])
    return b""


def back_hint():
    key = prefix_key()
    return f"Ctrl-{chr(key[0]+64)} Space / t" if key else "Ctrl-]"


def split_keys(chunk, prefix):
    """Keep an unfinished chord across reads. Never send its suffix to a different lane."""
    if not prefix or prefix not in chunk:
        return chunk, b"", False
    output = bytearray()
    while chunk:
        before, found, chunk = chunk.partition(prefix)
        output.extend(before)
        if not chunk:
            return bytes(output), found, False
        key, chunk = chunk[:1], chunk[1:]
        if key in (b" ", b"t"):
            return bytes(output), b"", True
        output.extend(prefix)
        if key != prefix:
            output.extend(key)
    return bytes(output), b"", False


def connect(api, row):
    saved = termios.tcgetattr(0)
    token = secrets.token_urlsafe(32)
    opts = dict(stream=token, request=row.get("request"))
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    screen = size = None
    prefix, pending = prefix_key(), b""
    if api.action(row, "attach", **opts).get("busy"):
        raise ValueError("In use elsewhere. Detach there with Ctrl-] first.")
    try:
        tty.setraw(0)
        sys.stdout.write("\033[?1049h")
        while True:
            try:
                dims = os.get_terminal_size(0)
                if dims != size:
                    api.action(row, "resize", cols=max(24, min(180, dims.columns)),
                               rows=max(8, min(64, dims.lines)), **opts)
                    size = dims
                frame = api.action(row, "frame", **opts)
            except (OSError, ValueError):
                latest = api.row(row["id"])
                if not latest["pane_pid"]:
                    return
                if row["agent_session"] and latest["agent_session"] != row["agent_session"]:
                    raise ValueError("Session changed. Reopen this lane.")
                if (row["agent_session"], row["request"]) == (latest["agent_session"], latest["request"]):
                    raise ValueError("Control expired. Reopen this lane.")
                # Never carry a buffered answer into a changed approval.
                termios.tcflush(0, termios.TCIFLUSH)
                decoder.reset()
                pending = b""
                row = latest
                opts["request"] = row["request"]
                if api.action(row, "attach", **opts).get("busy"):
                    raise ValueError("Another terminal has control.")
                screen = None
                continue
            if screen != frame:
                render(frame)
                screen = frame
            if not select.select([0], [], [], 0.1)[0]:
                continue
            chunk = os.read(0, 512)
            if not chunk or b"\x1d" in chunk:
                return
            data, pending, show = split_keys(pending + chunk, prefix)
            text = decoder.decode(data)
            if text:
                api.action(row, "input", text=text, **opts)
            if show:
                return row["id"]
    finally:
        with suppress(OSError, termios.error):
            termios.tcsetattr(0, termios.TCSAFLUSH, saved)
        with suppress(OSError):
            sys.stdout.write("\033[?2004l\033[?1l\033[?25h\033[0m\033[?1049l")
            sys.stdout.flush()
        with suppress(ValueError, OSError):
            api.action(row, "detach", stream=token)


def start(api, env, executable, previous=None, folder=None):
    if previous:
        folder = Path(previous["folder"])
        details = dict(name=previous["window"], workspace=previous["session"])
    else:
        folder = folder or Path.cwd()
        details = dict(name=folder.name or "root", workspace="next")
    if not folder.is_dir():
        raise ValueError("Project folder unavailable.")
    target = api.start(details, str(folder), executable, str(uuid4()), env, previous=previous)
    print(f"Pitwall · Local PTY · {target[4:12]} · {back_hint()} to leave", flush=True)
    for _ in range(120):
        row = api.row(target)
        if row["pane_pid"]:
            return connect(api, row)
        if not row["starting"]:
            break
        time.sleep(0.05)
    raise ValueError("Startup unconfirmed. Check the lane list before retrying.")


def count(env, event):
    if env.get("PITWALL_FEATURE_USAGE") != "off":
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run([ROOT / "bin/pitwall", "_feature", event], env=env, timeout=1,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def snapshot(api, selected):
    rows = local_inventory(api, strict=True)
    rows.sort(key=lambda r: (not r["favorite"], r["state"] != "asking", not r["unread"], -r["created"], r["id"]))
    preview = []
    for row in rows:
        if row["id"] == selected and row["pane_pid"]:
            try:
                preview = api.action(row, "preview")["output"].rstrip().splitlines()
            except (OSError, ValueError):
                preview = ["Preview unavailable"]
    return rows, preview


def draw(win, rows, row, preview, query, archive, message, accent, launch):
    height, width = win.getmaxyx()
    win.erase()

    def put(y, x, text, style=0, limit=None):
        if 0 <= y < height and x < width - 1:
            with suppress(curses.error):
                room = min(width - x - 1, limit or width)
                text = clean(text[:room])
                if not text.isascii():
                    for i, char in enumerate(text):
                        room -= 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
                        if room < 0:
                            text = text[:i]
                            break
                win.addstr(y, x, text, style)

    bold, active = curses.A_BOLD, curses.A_REVERSE
    put(0, 1, "pit", bold)
    put(0, 4, "wall", bold | accent)
    put(0, 11, " Lanes ", bold if archive else active)
    put(0, 20, " Archive ", active if archive else bold)
    if width >= 51:
        put(0, width - 19, f"{len(rows):3} · Local PTY", accent)
    put(2, 1, "❯ " + query[-max(1, width - 6):] + "▏", bold | accent)
    put(3, 1, "─" * width, accent)
    if height < 8 or width < 32:
        put(4, 1, "Resize terminal · Esc back")
        win.refresh()
        return
    split = max(34, width * 2 // 5) if width >= 76 else width
    room = height - 6
    offset = max(0, rows.index(row) - room + 1) if row else 0
    if not rows:
        put(5, 2, "No matches" if query else ("No ended lanes" if archive else "No live lanes"))
    for y, item in enumerate(rows[offset:offset + room], 4):
        status = "ended" if archive else item["display_state"]
        if item["unread"]:
            status = "unread" if status == "done" else status + "*"
        style = active if row is item else (accent if status == "asking" else 0)
        label = ("★ " if item["favorite"] else "  ") + item["window"]
        put(y, 1, label.ljust(split-23), style, split-23)
        put(y, split-22, f" {item['id'][4:12]} {status:>9} ", style)
    if row and split < width:
        for y in range(4, height - 2):
            put(y, split, "│")
        put(4, split + 2, row["window"] + " · " + row["harness"], bold)
        put(5, split + 2, row["folder"])
        for y, line in enumerate(preview[-max(1, height-9):], 7):
            if y < height - 2:
                put(y, split + 2, line)
    put(height-2, 1, message or ("→ a new   " if launch else "") + "Tab views   ↑↓ move   Esc back", accent)
    if row:
        action = f"Enter open   → actions   {back_hint()} back" if not archive else (
            "Enter resume" if launch and row["agent_session"] else "Ended")
        put(height-1, 1, row["id"][4:12] + "   " + action, bold)
    win.refresh()


def board(win, api, env, launch, worker, selected):
    curses.raw()
    curses.nonl()
    curses.set_escdelay(40)
    with suppress(curses.error):
        curses.curs_set(0)
    accent = curses.A_BOLD
    if curses.has_colors():
        with suppress(curses.error):
            curses.use_default_colors()
            curses.init_pair(1, 214 if curses.COLORS >= 256 else curses.COLOR_YELLOW, -1)
            accent = curses.color_pair(1)
    win.timeout(100)
    mark = "K"
    settings = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    with suppress(OSError, UnicodeError):
        if (settings / "pitwall/settings/keyboard-layout").read_text().strip() == "colemak":
            mark = "k"
    fetched = pending = None
    archive = False
    rows, preview = [], []
    query = mode = ""
    folder = None
    message = "Loading lanes…"
    due = 0
    dirty = True
    while True:
        if not mode and pending is not None and pending.done():
            try:
                fresh, lines = pending.result()
                if fetched != selected:
                    lines = []
                dirty |= rows != fresh or preview != lines
                rows, preview = fresh, lines
                if message in ("Loading lanes…", "Registry unavailable"):
                    message, dirty = "", True
            except (OSError, ValueError, KeyError, TypeError):
                rows, preview, message, dirty = [], [], "Registry unavailable", True
            pending = None
        visible = [r for r in rows if (r["state"] == "gone") == archive and
                   query.casefold() in " ".join((r["window"], r["folder"], r["id"], r["display_state"])).casefold()]
        row = next((r for r in visible if r["id"] == selected), None)
        if not row and visible and not selected:
            row = visible[0]
            selected = row["id"]
            due = 0
        elif selected and not row and rows:
            message = "Lane changed. Use ↑↓ to select."
            preview = []
        if not mode and pending is None and time.monotonic() >= due:
            fetched = selected
            pending = worker.submit(snapshot, api, selected if win.getmaxyx()[1] >= 76 else None)
            due = time.monotonic() + 1
        if dirty:
            draw(win, visible, row, preview, query, archive, message, accent, launch)
            dirty = False
        try:
            key = win.get_wch()
        except curses.error:
            continue
        if key == curses.KEY_RESIZE:
            mode = message = ""
            dirty, due = True, 0
            continue
        dirty = True
        message = ""
        if key == "\x03":
            return
        if key == "\x1b":
            if mode:
                mode = ""
            elif query:
                selected, query, preview = None, "", []
            else:
                return
            continue
        height, width = win.getmaxyx()
        if height < 8 or width < 32:
            mode = ""
            continue
        try:
            if mode:
                action, mode = mode, ""
                if action == "actions" and key == "a" and launch:
                    folder = Path(row["folder"]) if row else Path.cwd()
                    mode, message = "new", f"Start Codex? y / Esc   {folder}"
                elif action == "actions" and key == "*" and row and row["pane_pid"]:
                    api.action(row, "favorite", favorite=not row["favorite"])
                    count(env, "pty-favorite")
                elif action == "actions" and key == mark and row and row["review"]:
                    api.action(row, "read", result=row["review"])
                    count(env, "pty-mark-read")
                elif key == "y" and action in ("new", "resume"):
                    curses.endwin()
                    selected = start(api, env, launch, row if action == "resume" else None,
                                     folder if action == "new" else None)
                    archive, query = False, ""
                else:
                    message = "Cancelled"
                due = 0
            elif key in ("\t", curses.KEY_BTAB):
                archive = not archive
                query, selected = "", None
            elif key in (curses.KEY_DOWN, "\x0e", "\n", curses.KEY_UP, "\x05", "\x0b"):
                step = 1 if key in (curses.KEY_DOWN, "\x0e", "\n") else -1
                if visible:
                    index = (visible.index(row) + step) % len(visible) if row else 0
                    selected = visible[index]["id"]
            elif key == curses.KEY_RIGHT and not archive and (launch or (row and row["pane_pid"])):
                mode = "actions"
                if row and row["pane_pid"]:
                    message = "* favorite   " + (f"{mark} mark read   " if row["review"] else "")
                message += ("a new lane   " if launch else "") + "Esc back"
            elif key in ("\r", curses.KEY_ENTER) and row:
                if row["pane_pid"]:
                    curses.endwin()
                    connect(api, row)
                elif archive and launch and row["agent_session"]:
                    mode, message = "resume", "Resume saved conversation? y / Esc"
                else:
                    message = "Lane unavailable"
                due = 0
            elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                query, selected = query[:-1], None
            elif isinstance(key, str) and key.isprintable():
                if not query:
                    worker.submit(count, env, "pty-search")
                query, selected = query + key, None
        except (ValueError, OSError) as exc:
            message = str(exc)
            if not curses.isendwin():
                # Drop the old result before accepting another action on this lane.
                rows, preview, pending, due = [], [], None, 0
        if curses.isendwin():
            # A pre-attach snapshot may be hours old when the user detaches.
            pending, due = None, 0
            if not message:
                rows, preview, message = [], [], "Loading lanes…"
            win.clearok(True)
            curses.raw()
            curses.nonl()
            curses.flushinp()
        if selected != fetched:
            preview, due = [], 0


def dashboard(api, env, launch=None, selected=None):
    if not os.isatty(0) or not os.isatty(1) or os.getenv("TERM", "dumb") == "dumb":
        raise ValueError("Open an interactive terminal.")
    count(env, "pty-dashboard")
    with ThreadPoolExecutor(max_workers=1) as worker:
        curses.wrapper(board, api, env, launch, worker, selected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="pitwall dash")
    parser.add_argument("--pty-state", type=Path, required=True)
    parser.add_argument("--pty-host", type=Path, help="enable launch and resume using this local PTY host")
    args = parser.parse_args()
    if not args.pty_state.is_absolute() or not args.pty_state.is_dir():
        parser.error("Choose an existing absolute local terminal state directory.")
    if args.pty_host and not args.pty_host.is_absolute():
        parser.error("Choose an absolute local terminal host path.")
    try:
        api = PtyLanes(args.pty_state, args.pty_host)
        executable = api.agent(os.environ)
        if args.pty_host and not executable:
            parser.error("Local terminal host or Codex unavailable.")
        dashboard(api, os.environ, executable)
    except (ValueError, OSError, curses.error) as error:
        parser.error(clean(str(error)))
