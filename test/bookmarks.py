import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time


cli = Path(__file__).resolve().parents[1] / "bin/pitwall"

with tempfile.TemporaryDirectory(prefix="pitwall-bookmarks-", dir="/tmp") as directory:
    root = Path(directory)
    socket = root / "tmux"
    env = dict(os.environ, TMUX=f"{socket},0,0", XDG_STATE_HOME=str(root / "state"))
    env.pop("TMUX_PANE", None)

    def tmux(*args):
        return subprocess.check_output(["tmux", "-S", str(socket), "-f", "/dev/null", *args],
                                       env=env, text=True, timeout=5).strip()

    def pitwall(*args, check=True):
        return subprocess.run([str(cli), *args], env=env, capture_output=True, text=True, timeout=10, check=check)

    def screen_contains(text):
        until = time.monotonic() + 10
        while time.monotonic() < until:
            screen = tmux("capture-pane", "-pt", "dashboard")
            if text in screen:
                return
            time.sleep(.1)
        raise AssertionError(f"Dashboard did not show {text!r}\n{screen}")

    try:
        tmux("new-session", "-d", "-s", "project", "-n", "keep", "sleep 120")
        tmux("set", "-g", "default-shell", "/bin/sh")
        tmux("set", "-g", "@pitwall-state-fmt", "#{@pitwall_state}")
        tmux("set", "-g", "@pitwall-resume-codex", "printf 'resumed %s\\n' '{id}'")
        panes = []
        for name in ("first", "second"):
            pane = tmux("new-window", "-dP", "-t", "project:", "-c", directory,
                        "-n", name, "-F", "#{pane_id}", "sleep 120")
            tmux("set", "-p", "-t", pane, "@pitwall_session", name)
            tmux("set", "-p", "-t", pane, "@pitwall_harness", "codex")
            tmux("set", "-p", "-t", pane, "@pitwall_state", "idle")
            panes.append(pane)

        server = tmux("display-message", "-p", "#{pid}:#{start_time}")
        assert pitwall("bookmark", "save", "one", panes[0], "1:1", check=False).returncode
        assert pitwall("bookmark", "save", "one", panes[0], server, "old-thread", check=False).returncode
        row = next(row for row in json.loads(pitwall("ls", "--json", "--agent-session").stdout)
                   if row["id"] == panes[0])
        tmux("set", "-p", "-t", panes[0], "@pitwall_harness", "claude")
        assert pitwall("bookmark", "save", "stale", panes[0], server, "first", row["action_target"],
                       check=False).returncode
        tmux("set", "-p", "-t", panes[0], "@pitwall_harness", "codex")
        assert pitwall("bookmark", "save", "one", panes[0], server).stdout.startswith("Bookmarked 1 ")
        assert pitwall("bookmark", "save", "all").stdout.startswith("Bookmarked 2 ")
        assert pitwall("bookmark", "list").stdout.split() == ["all", "one"]
        assert pitwall("bookmark", "save", "one", check=False).returncode
        assert pitwall("bookmark", "save", "../escaped", check=False).returncode
        store = root / "state/pitwall/bookmarks"
        assert (store / "one/first").stat().st_mode & 0o077 == 0
        assert sorted(file.name for file in (store / "all").iterdir()) == ["first", "second"]
        assert "nothing to restore" in pitwall("bookmark", "resume", "all", "--dry").stdout

        dashboard = shlex.quote(str(cli.with_name("pitwall-dash")))
        tmux("new-session", "-d", "-s", "dashboard", "-x", "108", "-y", "34",
             f"export TERM=xterm-256color PITWALL_FROM={panes[0]}; exec {dashboard}")
        screen_contains("first")
        tmux("send-keys", "-t", "dashboard", "C-s")
        screen_contains("to FIRST")
        tmux("set", "-p", "-t", panes[0], "@pitwall_session", "replacement")
        tmux("send-keys", "-t", "dashboard", "-l", "fixture-message")
        tmux("send-keys", "-t", "dashboard", "Enter")
        screen_contains("the lane changed · nothing sent")
        tmux("set", "-p", "-t", panes[0], "@pitwall_session", "first")
        tmux("select-pane", "-t", panes[0], "-T", "Fixture conversation restored")
        screen_contains("Fixture conversation restored")
        tmux("send-keys", "-t", "dashboard", "Right")
        screen_contains("ACTIONS ON FIRST")
        tmux("send-keys", "-t", "dashboard", "b")
        screen_contains("bookmark first")
        tmux("send-keys", "-t", "dashboard", "-l", "from-dashboard")
        tmux("send-keys", "-t", "dashboard", "Enter")
        screen_contains("Bookmarked as from-dashboard.")
        assert sorted(file.name for file in (store / "from-dashboard").iterdir()) == ["first"]
        missing_folder = root / "later-removed"
        missing_folder.mkdir()
        missing = tmux("new-window", "-dP", "-t", "project:", "-c", str(missing_folder),
                       "-n", "third", "-F", "#{pane_id}", "sleep 120")
        tmux("set", "-p", "-t", missing, "@pitwall_session", "third")
        tmux("set", "-p", "-t", missing, "@pitwall_harness", "codex")
        tmux("set", "-p", "-t", missing, "@pitwall_state", "idle")
        tmux("send-keys", "-t", "dashboard", "Escape")
        screen_contains("COMMANDS")
        tmux("send-keys", "-t", "dashboard", "-l", "bookmark all lanes")
        screen_contains("Bookmark all lanes")
        tmux("send-keys", "-t", "dashboard", "Enter")
        screen_contains("bookmark all lanes ❯")
        tmux("send-keys", "-t", "dashboard", "-l", "all-from-dashboard")
        tmux("send-keys", "-t", "dashboard", "Enter")
        screen_contains("Bookmarked as all-from-dashboard.")
        screen_contains("◇ all-from-dashboard")
        assert sorted(file.name for file in (store / "all-from-dashboard").iterdir()) == ["first", "second", "third"]
        tmux("send-keys", "-t", "dashboard", "-l", "all-from-dashboard")
        screen_contains("find a bookmark")
        tmux("send-keys", "-t", "dashboard", "Enter")
        screen_contains("yes, resume all-from-dashboard")
        tmux("send-keys", "-t", "dashboard", "Escape")
        screen_contains("review resume")
        assert "nothing to restore" in pitwall("bookmark", "resume", "all-from-dashboard", "--dry").stdout

        record = store / "one/first"
        fields = record.read_text().rstrip("\n").split("\t")
        fields[8] = "1"
        record.write_text("\t".join(fields) + "\n")
        tmux("set", "-p", "-t", panes[0], "@pitwall_state", "gone")
        tmux("set", "-p", "-t", panes[0], "@pitwall_resume_pending", "codex:9999999999")
        assert "nothing to restore" in pitwall("bookmark", "resume", "one", "--dry").stdout
        tmux("set", "-pu", "-t", panes[0], "@pitwall_resume_pending")
        tmux("kill-pane", "-t", panes[1])
        tmux("kill-pane", "-t", missing)
        missing_folder.rmdir()
        before = (store / "all/first").read_bytes()
        assert pitwall("bookmark", "resume", "one", "--dry").stdout.count("would ") == 1
        assert pitwall("bookmark", "resume", "all", "--dry").stdout.count("would ") == 2
        assert "Unavailable bookmarked lanes: 1." in pitwall("bookmark", "resume", "all-from-dashboard", "--dry").stdout
        tmux("send-keys", "-t", "dashboard", "Enter")
        screen_contains("yes, resume all-from-dashboard")
        tmux("send-keys", "-t", "dashboard", "y")
        screen_contains("2 of 2 recoverable lanes. Unavailable bookmarked lanes: 1.")
        resumed = tmux("list-panes", "-a", "-f",
                       "#{&&:#{@pitwall_resume_pending},#{==:#{@pitwall_session},first}}", "-F", "#{pane_id}")
        assert resumed.startswith("%") and resumed != panes[0]
        tmux("set", "-g", "@pitwall_quota_at", str(int(time.time())))
        subprocess.run([str(cli.with_name("pitwall-hook")), "SessionStart", "codex"],
                       input=json.dumps({"session_id": "first", "cwd": directory}), text=True,
                       env=dict(env, TMUX_PANE=panes[0]), timeout=5, check=True)
        assert tmux("display-message", "-p", "-t", resumed, "#{@pitwall_resumed_session}") == "first"
        assert "nothing to restore" in pitwall("bookmark", "resume", "all", "--dry").stdout
        assert tmux("display-message", "-p", "-t", panes[0], "#{@pitwall_state}") == "gone"
        assert (store / "all/first").read_bytes() == before
        assert "keep" in tmux("list-windows", "-t", "project", "-F", "#{window_name}").splitlines()

        tmux("new-session", "-d", "-s", "review", "sleep 120")
        fallback = tmux("new-session", "-dP", "-s", "pitwall-review-2", "-F", "#{session_id}", "sleep 120")
        tmux("set", "-t", fallback, "@pitwall_managed_bucket", "review")
        tmux("set", "-g", "@pitwall_automanaged", "on")
        pitwall("_restore-checkpoint")
        assert tmux("display-message", "-p", "-t", fallback, "#{session_name}") == "pitwall-review-2"
        tmux("rename-session", "-t", "review", "manual-review")
        pitwall("_restore-checkpoint")
        assert tmux("display-message", "-p", "-t", fallback, "#{session_name}") == "review"
        tmux("has-session", "-t", "=manual-review")
    finally:
        tmux("kill-server")

print("ok   manual lane and fleet bookmarks, guarded resume and short workspace names")
