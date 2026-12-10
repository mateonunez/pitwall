import os
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


root = Path(__file__).resolve().parents[1]
real_tmux = shutil.which("tmux")
with tempfile.TemporaryDirectory(prefix="pitwall-fetch-", dir="/tmp") as directory:
    fixture = Path(directory).resolve()
    socket = fixture / "tmux.sock"
    shim = fixture / "tmux"
    shim.write_text('''#!/bin/sh
if [ "${1:-}" = display ] && [ "${3:-}" = '#{@pitwall_quota_plain}' ]; then
  if [ -f "$PITWALL_FETCH_TEST/armed" ] && mkdir "$PITWALL_FETCH_TEST/claim" 2>/dev/null; then
    "$PITWALL_TEST_TMUX" "$@" >"$PITWALL_FETCH_TEST/old-options" || exit
    touch "$PITWALL_FETCH_TEST/ready"
    for turn in $(seq 1 200); do [ ! -f "$PITWALL_FETCH_TEST/release" ] || break; sleep .1; done
    cat "$PITWALL_FETCH_TEST/old-options"
    exit
  fi
  if [ -f "$PITWALL_FETCH_TEST/hold" ]; then
    touch "$PITWALL_FETCH_TEST/hold-ready"
    for turn in $(seq 1 200); do [ -f "$PITWALL_FETCH_TEST/hold" ] || break; sleep .1; done
  fi
fi
exec "$PITWALL_TEST_TMUX" "$@"
''')
    shim.chmod(0o700)
    env = dict(os.environ, XDG_STATE_HOME=directory, XDG_CONFIG_HOME=directory, XDG_DATA_HOME=directory,
               XDG_CACHE_HOME=directory, PITWALL_FETCH_TEST=str(fixture), PITWALL_TEST_TMUX=real_tmux)
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    mux = [real_tmux, "-S", str(socket), "-f", "/dev/null"]

    def tmux(*args):
        return subprocess.check_output(mux + list(args), env=env, text=True).strip()

    def wait_for(predicate, description):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.04)
        raise AssertionError(f"{description}\n{tmux('capture-pane', '-p', '-t', 'ui')}")

    def wait_screen(label):
        wait_for(lambda: label in tmux("capture-pane", "-p", "-t", "ui"), label)

    def wait_divider(width):
        column = width * 48 // 100 + 1
        wait_for(lambda: any("○ alpha" in line and line.find("│") == column
                             for line in tmux("capture-pane", "-p", "-t", "ui").splitlines()),
                 f"Dashboard places its divider at column {column + 1}")

    try:
        tmux("new-session", "-d", "-s", "lab", "-n", "alpha", "-c", directory, "exec sleep 180")
        tmux("new-window", "-d", "-t", "lab:", "-n", "beta", "-c", directory, "exec sleep 180")
        tmux("new-session", "-d", "-s", "oss", "-n", "keep", "-c", directory, "exec sleep 180")
        tmux("set", "-g", "@pitwall-state-fmt", "#{@pitwall_state}")
        for lane in ("lab:alpha", "lab:beta", "oss:keep"):
            tmux("set", "-p", "-t", lane, "@pitwall_harness", "codex")
            tmux("set", "-p", "-t", lane, "@pitwall_state", "idle")
        alpha = tmux("display", "-p", "-t", "lab:alpha", "#{pane_id}")
        bash = os.environ.get("PITWALL_TEST_BASH", shutil.which("bash"))
        command = shlex.join(["env", f"PATH={fixture}:{env['PATH']}", f"PITWALL_FROM={alpha}", "TERM=xterm-256color",
                              bash, str(root / "bin/pitwall-dash")])
        tmux("new-session", "-d", "-s", "ui", "-x", "150", "-y", "45", command)
        wait_screen("▌  ○ alpha")
        (fixture / "armed").touch()
        wait_for((fixture / "ready").exists, "Background fetch is holding the old workspace options")

        tmux("send-keys", "-t", "ui", "C-w")
        wait_screen("move to")
        tmux("send-keys", "-t", "ui", "-l", "oss")
        wait_screen("move to ❯ oss")
        tmux("send-keys", "-t", "ui", "Enter")
        wait_screen("moved to oss")
        tmux("send-keys", "-t", "ui", "-l", "undo")
        wait_screen("Undo the last move")

        (fixture / "hold").touch()
        (fixture / "release").touch()
        wait_for((fixture / "hold-ready").exists, "The next background refresh has started")
        wait_screen("Undo the last move")
        assert tmux("show", "-gqv", "@pitwall_last_move").endswith("=lab")
        (fixture / "hold").unlink()
        tmux("send-keys", "-t", "ui", "Enter")
        wait_for(lambda: set(tmux("list-windows", "-t", "=lab", "-F", "#W").splitlines()) == {"alpha", "beta"},
                 "Undo restored the original workspace")
        wait_screen("moved back")
        tmux("resize-window", "-t", "ui:", "-x", "76", "-y", "25")
        wait_divider(76)
        tmux("resize-window", "-t", "ui:", "-x", "112", "-y", "35")
        tmux("resize-window", "-t", "ui:", "-x", "150", "-y", "45")
        wait_divider(150)
    finally:
        (fixture / "release").touch()
        (fixture / "hold").unlink(missing_ok=True)
        subprocess.run(mux + ["kill-server"], env=env, capture_output=True)

print("ok   a returning background fetch keeps the latest dashboard move undoable")
print("ok   rapid resizes leave the dashboard columns aligned")
