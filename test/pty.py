"""Exercise the local terminal through the same HTTP surface used by the workspace."""

from contextlib import contextmanager, closing
import http.client
import json
import os
from pathlib import Path
import selectors
import signal
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
HOST = Path(sys.argv[1]).resolve()


def read_event(response):
    for line in iter(response.readline, b""):
        if line.startswith(b"data: "):
            return json.loads(line[6:])
    raise AssertionError("terminal stream ended")


class Workspace:
    def __init__(self, process, port):
        self.process = process
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"
        self.token = self.get("/api/control")["token"]

    def get(self, path, status=200):
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as connection:
            connection.request("GET", path)
            response = connection.getresponse()
            body = response.read()
            assert response.status == status, (path, response.status, body)
            return json.loads(body) if status == 200 else body

    def post(self, path, payload, status=204):
        headers = {"Content-Type": "application/json", "Origin": self.origin, "X-Pitwall-Control": self.token}
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as connection:
            connection.request("POST", "/api/" + path, json.dumps(payload), headers)
            response = connection.getresponse()
            body = response.read()
            assert response.status == status, (path, response.status, body)

    @contextmanager
    def stream(self, lane):
        params = dict(lane=lane["terminal"], conversation=lane["conversation"])
        if request := lane.get("request"):
            params["request"] = request
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)) as connection:
            connection.request("GET", "/api/terminal/frame?" + urlencode(params))
            response = connection.getresponse()
            assert response.status == 200
            try:
                yield response
            finally:
                if connection.sock:
                    connection.sock.shutdown(socket.SHUT_RDWR)
                response.close()

    def preview(self, lane):
        return self.get("/api/terminal/preview?" + urlencode(dict(lane=lane["terminal"], conversation=lane["conversation"])))

    def lanes(self):
        return self.get("/api/snapshot")["lanes"]


@contextmanager
def serve(env, state, scopes, port=0, feature_usage=False):
    command = [str(ROOT / "bin/pitwall"), "mobile", "--control", "--pty-host", str(state.parent / "host"),
               "--pty-state", str(state), "--port", str(port)]
    if feature_usage:
        command.append("--feature-usage")
    for scope in scopes:
        command.extend(("--exact-root", str(scope)))
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, text=True) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                assert selector.select(6), "workspace did not start"
            address = process.stdout.readline().strip().split()[-1]
            yield Workspace(process, urlsplit(address).port)
        finally:
            process.terminate()


def until(read, predicate):
    for _ in range(120):
        value = read()
        if predicate(value):
            return value
        time.sleep(0.05)
    raise AssertionError(value)


def lane_in(workspace, name):
    return next((lane for lane in workspace.lanes() if lane["name"] == name), {})


def prepare(directory):
    temp = Path(directory).resolve()
    projects = [temp / name for name in ("gallery", "design", "outside")]
    for path in projects:
        path.mkdir()
    wrapper = temp / "codex"
    wrapper.write_text(f"""#!/bin/sh
set -eu
event() {{ printf '{{"session_id":"%s","turn_id":"%s","cwd":"%s"}}' "$session" "${{turn:-}}" "$PWD" | {shlex.quote(str(ROOT / 'bin/pitwall-hook'))} "$1" codex; }}
if [ "${{1:-}}" = --no-daemon ]; then shift; fi
if [ "${{1:-}}" = resume ]; then
  session=$2
else
  session=$(python3 -c 'from uuid import uuid4; print(uuid4())')
fi
[ "${{1:-}}" != -- ] || echo launched >> {shlex.quote(str(temp / "prompt-launches"))}
[ "${{1:-}}" != -- ] || printf 'First prompt <%s>\\n' "$2"
if [ "${{1:-}}" = resume ]; then
  printf 'Restored exact session\\n'
  while [ ! -e {shlex.quote(str(temp / "confirm-resume"))} ]; do sleep 0.05; done
fi
# The fixture is a shell script, so process discovery cannot recognize it as Codex.
if [ -z "${{PITWALL_PTY_SOCKET:-}}" ] && [ -n "${{TMUX_PANE:-}}" ]; then
  tmux set -p -t "$TMUX_PANE" @pitwall_session "$session"
fi
event SessionStart
printf 'Codex fixture ready\\n'
while IFS= read -r line; do
  case $line in
    wait) turn=first; event UserPromptSubmit; event PermissionRequest; printf 'Waiting in gallery\\n' ;;
    finish) event Stop; printf 'Gallery result\\n' ;;
    exit) exit ;;
    size) stty size ;;
    *) printf 'Gallery received %s\\n' "$line" ;;
  esac
done
""")
    wrapper.chmod(0o700)
    host = temp / "host"
    host.write_text(f"""#!/bin/sh
if [ "$1" = serve ]; then printf '%s\n' "$$" > "${{3%/*}}/host.pid"; fi
exec {shlex.quote(str(HOST))} "$@"
""")
    host.chmod(0o700)
    env = dict(os.environ, PATH=f"{temp}{os.pathsep}{os.environ['PATH']}", HOME=str(temp),
               XDG_STATE_HOME=str(temp / "state"), XDG_CONFIG_HOME=str(temp / "config"))
    tmux = ["tmux", "-S", str(temp / "tmux")]
    env["TMUX"] = f"{temp / 'tmux'},0,0"
    subprocess.run(tmux + ["-f", "/dev/null", "new-session", "-d", "-s", "studio", "-n", "design", "-c",
                           str(projects[1]), "while IFS= read -r line; do printf 'Design received %s\\n' \"$line\"; done"],
                   env=env, check=True)
    subprocess.run(tmux + ["run-shell", shlex.quote(str(ROOT / "pitwall.tmux"))], env=env, check=True)
    for key, value in (("state", "idle"), ("harness", "codex"), ("session", "design-id")):
        subprocess.run(tmux + ["set", "-p", "-t", "studio:design", f"@pitwall_{key}", value], env=env, check=True)
    return env, temp / "lanes", projects, tmux


def check_request_change(workspace, lane, env, session):
    """Keep the original HTTP stream open while an approval replaces another."""
    def emit(event, turn=""):
        subprocess.run([ROOT / "bin/pitwall-hook", event, "codex"], env=env, check=True,
                       input=json.dumps(dict(session_id=session, turn_id=turn)), text=True)
        return next(row for row in workspace.lanes() if row.get("terminal") == lane["terminal"])

    assert emit("PreToolUse")["state"] == "working"
    first = emit("PermissionRequest", "018cffff-ffff-7000-8000-000000000000")
    assert first["state"] == "asking" and first["request"]
    assert emit("SessionStart")["request"] == first["request"]
    with workspace.stream(first) as response:
        stream = read_event(response)["stream"]
        second = emit("PermissionRequest", "018d0000-0000-7000-8000-000000000000")
        assert second["state"] == "asking" and second["request"] != first["request"]
        workspace.post("terminal/input", dict(lane=first["terminal"], stream=stream,
                                              sequence=1, input="stale-answer\r"), 409)
    assert "stale-answer" not in workspace.preview(second)["output"]


def replay_turns(workspace, lane, env, session, pty_state=None):
    """Compare identities by order of appearance, independent of host clocks and PIDs."""
    check_request_change(workspace, lane, env, session)
    questions, results, trace = {}, {}, []
    for line in (ROOT / "test/fixtures/codex-turns.txt").read_text().splitlines():
        event, turn, expected = line.split()
        subprocess.run([ROOT / "bin/pitwall-hook", event, "codex"], env=env, check=True,
                       input=json.dumps(dict(session_id=session, turn_id=turn)), text=True)
        view = next(row for row in workspace.lanes() if row.get("terminal") == lane["terminal"])
        assert view["conversation"] == lane["conversation"]
        assert (view["state"], view["unread"]) == (expected, expected == "done"), line
        assert bool(view.get("request")) == (expected == "asking"), line
        if pty_state:
            inventory = json.loads(subprocess.check_output(
                [ROOT / "bin/pitwall", "sessions", "--json", "--pty-state", pty_state], env=env))
            local = [row for row in inventory["sessions"] if row["source"] == "local-pty"]
            assert len(local) == 1 and local[0]["id"] == lane["terminal"]
            assert (local[0]["state"], local[0]["unread"]) == (view["state"], view["unread"])
        request = view.get("request")
        result = view.get("result")
        if result:
            assert result["reviewedAt"] is None
            if view["unread"]:
                assert result["id"] == view["review"]
        trace.append((view["state"], view["unread"],
                      questions.setdefault(request, len(questions)) if request else None,
                      results.setdefault(result["id"], len(results)) if result else None))
    assert len(questions) == 2 and len(results) == 2
    return trace, view["result"]["id"]


def test_reconnect(env, state, projects, tmux):
    with serve(env, state, projects[:2]) as workspace:
        port = workspace.port
        # A failed source must leave the other terminals visible. A healthy
        # empty source must be distinguishable from a failed read.
        missing = state.with_name("unavailable")
        state.rename(missing)
        try:
            degraded = workspace.get("/api/snapshot")
            assert [row["name"] for row in degraded["lanes"]] == ["design"]
            assert degraded["sources"] == {"tmux": "available", "local-pty": "unavailable"}
        finally:
            missing.rename(state)
        healthy = workspace.get("/api/snapshot")
        assert healthy["sources"] == {"tmux": "available", "local-pty": "available"}
        assert healthy["revision"] > degraded["revision"]
        discovery = workspace.get("/api/launch")
        assert discovery["localAgents"] == [{"id": "codex", "label": "Codex"}]
        project = next(project["id"] for project in discovery["projects"] if project["name"] == "gallery")
        request = str(uuid4())
        prompt = "--literal prompt with 'quotes' and àccents\nSecond line"
        start = dict(project=project, agent="codex", backend="pty", request=request, prompt=prompt)
        workspace.post("lane/start", start)
        workspace.post("lane/start", start)
        workspace.post("lane/start", dict(start, backend="tmux", prompt=""), 409)
        gallery = until(lambda: lane_in(workspace, "gallery"), lambda lane: lane.get("state") == "idle")
        output = workspace.preview(gallery)["output"]
        assert output.count(f"First prompt <{prompt}>") == 1, output
        workspace.post("lane/start", dict(start, prompt="Different prompt"), 409)
        design = lane_in(workspace, "design")
        assert gallery["backend"] == "pty" and design["terminal"].startswith("%")
        assert workspace.get("/api/launch/progress?request=" + request)["terminal"] == gallery["terminal"]
        with workspace.stream(gallery) as response:
            frame = read_event(response)
            stream = frame["stream"]
            assert frame["pty"] and (frame["cols"], frame["rows"]) == (92, 26)
            with serve(env, state, projects[:2]) as second_workspace:
                with second_workspace.stream(gallery) as second_stream:
                    assert second_stream.readline() == b"event: busy\n"
            workspace.post("terminal/resize", dict(lane=gallery["terminal"], stream=stream, cols=51, rows=17))
            frame = read_event(response)
            assert (frame["cols"], frame["rows"]) == (51, 17)
            packet = dict(lane=gallery["terminal"], stream=stream, sequence=1, input="size\r")
            workspace.post("terminal/input", packet)
            workspace.post("terminal/input", dict(packet, lane=design["terminal"]), 409)
            workspace.post("terminal/input", packet)
            until(lambda: workspace.preview(gallery)["output"], lambda text: "17 51" in text)
            assert "17 51" not in workspace.preview(design)["output"]
            workspace.post("terminal/input", dict(packet, sequence=2, input="wait\r"))
            waiting = until(lambda: lane_in(workspace, "gallery"), lambda lane: lane.get("state") == "asking")
            workspace.post("terminal/input", dict(packet, sequence=3, input="stale\r"), 409)
        with serve(env, state, [projects[2]]) as out_of_scope:
            assert not out_of_scope.lanes()
            query = urlencode(dict(lane=gallery["terminal"], conversation=gallery["conversation"]))
            out_of_scope.get("/api/terminal/preview?" + query, 404)
    features = Path(env["XDG_STATE_HOME"]) / "pitwall/features"
    assert all(not line.startswith("web-") for log in features.glob("*.log") for line in log.read_text().splitlines())
    metrics_env = dict(env, PITWALL_FEATURE_USAGE="on", PITWALL_FEATURE_COUNT="7")
    with serve(metrics_env, state, projects[:2], port=port, feature_usage=True) as workspace:
        workspace.post("lane/start", start)
        assert len(list(state.glob("*/lane.json"))) == 1
        reopened = lane_in(workspace, "gallery")
        assert reopened["terminal"] == gallery["terminal"]
        assert (state.parent / "prompt-launches").read_text().splitlines() == ["launched"]
        assert reopened["conversation"] == gallery["conversation"] and reopened["request"] == waiting["request"]
        assert "Waiting in gallery" in workspace.preview(reopened)["output"]
        assert "stale" not in workspace.preview(reopened)["output"]
        workspace.post("terminal/input", packet, 409)
        with workspace.stream(reopened) as response:
            live = read_event(response)
            workspace.post("terminal/input", dict(packet, stream=live["stream"], input="finish\r"))
            workspace.post("terminal/release", dict(lane=gallery["terminal"], stream=live["stream"]))
        reviewed = until(lambda: lane_in(workspace, "gallery"), lambda lane: lane.get("state") == "done")
        identity = dict(lane=gallery["terminal"], conversation=gallery["conversation"])
        assert reviewed["result"]["id"] == reviewed["review"]
        workspace.post("lane/complete-review", dict(identity, result=reviewed["review"]))
        assert lane_in(workspace, "gallery")["result"]["reviewedAt"] is not None
        with workspace.stream(gallery) as response:
            live = read_event(response)
            old_input = dict(packet, stream=live["stream"], input="input from the crashed terminal\r")
            host_pid_file = state / gallery["terminal"].removeprefix("pty-") / "host.pid"
            os.kill(int(host_pid_file.read_text()), signal.SIGKILL)
            host_pid_file.unlink()
            response.read()
        ended = until(lambda: lane_in(workspace, "gallery"), lambda lane: lane.get("state") == "gone")
        assert ended.get("terminal") is None and ended["resume"]
        assert lane_in(workspace, "design")["terminal"] == design["terminal"]
        workspace.post("terminal/input", old_input, 409)
        saved = workspace.get("/api/recovery")
        assert [(lane["name"], lane["backend"], lane["receiptKey"]) for lane in saved] == [
            ("gallery", "pty", gallery["conversation"]),
        ]
        archive = [str(ROOT / "bin/pitwall"), "archive", "--pty-state", str(state), "--pty-host", str(state.parent / "host")]
        cli = json.loads(subprocess.check_output(archive + ["--json"], env=env))
        assert cli[0]["receiptKey"] == saved[0]["receiptKey"] and cli[0]["folder"] == str(projects[0])
        host = state.parent / "host"
        host.chmod(0o600)
        assert not workspace.get("/api/recovery")[0]["available"]
        workspace.post("lane/restore", dict(saved=saved[0]["id"], request=str(uuid4())), 409)
        host.chmod(0o700)
        metadata = host_pid_file.parent / "lane.json"
        original = metadata.read_bytes()
        metadata.write_text(json.dumps(dict(json.loads(original), folder=str(projects[1]))))
        assert workspace.get("/api/recovery")[0]["id"] != saved[0]["id"], "selection followed a moved record"
        workspace.post("lane/restore", dict(saved=saved[0]["id"], request=str(uuid4())), 409)
        metadata.write_bytes(original)
        with serve(env, state, projects[1:2]) as out_of_scope:
            assert out_of_scope.get("/api/recovery") == []
            out_of_scope.post("lane/restore", dict(saved=saved[0]["id"], request=str(uuid4())), 409)
        assert ended["resume"] == saved[0]["id"]
        resume = str(uuid4())
        recovery = dict(saved=ended["resume"], request=resume)
        workspace.post("lane/restore", recovery)
        workspace.post("lane/restore", recovery)
        progress = "/api/launch/progress?request=" + resume
        target = "pty-" + resume.replace("-", "")
        row = until(lambda: lane_in(workspace, "gallery"), lambda lane: lane.get("terminal") == target)
        assert row["conversation"] == gallery["conversation"]
        assert workspace.get(progress) == {"state": "starting"}
        (state.parent / "confirm-resume").touch()
        starts = until(lambda: workspace.get(progress), lambda value: value["state"] == "ready")
        assert starts["terminal"] != gallery["terminal"] and starts["conversation"] == gallery["conversation"]
        restored = until(lambda: workspace.preview(starts)["output"], lambda text: "Restored exact session" in text)
        assert "First prompt" not in restored and "input from the crashed terminal" not in restored
        workspace.post("terminal/input", dict(old_input, lane=starts["terminal"]), 409)
        workspace.post("lane/resume-local", dict(identity, request=str(uuid4())), 404)
        workspace.post("lane/restore", dict(recovery, request=str(uuid4())), 409)
        assert workspace.get("/api/recovery") == []
        counts = subprocess.check_output([str(ROOT / "bin/pitwall"), "features"], env=env, text=True)
        web_counts = {fields[0]: int(fields[-1]) for line in counts.splitlines()
                      if (fields := line.split()) and fields[0].startswith("web-")}
        assert web_counts == {
            "web-restore-requested": 1, "web-restore-rejected": 3, "web-restore-unconfirmed": 0,
            "web-start-requested": 0, "web-start-rejected": 0, "web-start-unconfirmed": 0,
        }
        with workspace.stream(starts) as response:
            live = read_event(response)
            workspace.post("terminal/input", dict(lane=starts["terminal"], stream=live["stream"], sequence=1, input="exit\r"))
        until(lambda: lane_in(workspace, "gallery"), lambda lane: lane.get("state") == "gone")
        design_project = next(project["id"] for project in workspace.get("/api/launch")["projects"]
                              if project["name"] == "design")
        tmux_request = str(uuid4())
        workspace.post("lane/start", dict(project=design_project, agent="codex", backend="tmux", request=tmux_request))
        tmux_progress = "/api/launch/progress?request=" + tmux_request
        started_tmux = until(lambda: workspace.get(tmux_progress), lambda value: value["state"] == "ready")
        assert started_tmux["terminal"] != design["terminal"] and started_tmux["conversation"] != design["conversation"]
        assert "Codex fixture ready" in workspace.preview(started_tmux)["output"]
        pane = started_tmux["terminal"].split(",")[0]
        tmux_session = subprocess.check_output(
            tmux + ["display", "-p", "-t", pane, "#{@pitwall_session}"], env=env, text=True).strip()
        assert tmux_session
        tmux_trace, _ = replay_turns(workspace, started_tmux, dict(env, TMUX_PANE=pane), tmux_session)
        subprocess.run(tmux + ["kill-server"], env=env, check=True)
        remaining = workspace.get("/api/snapshot")
        assert remaining["sources"] == {"tmux": "unavailable", "local-pty": "available"}
        assert [lane["name"] for lane in remaining["lanes"]] == ["gallery"]
        assert workspace.get("/api/health")["workspace"] == "ready"
        final = json.loads(subprocess.check_output(archive + ["--json"], env=env))
        assert sorted((row["backend"], row["receiptKey"], row["available"]) for row in final) == [
            ("pty", gallery["conversation"], True), ("tmux", started_tmux["conversation"], False),
        ], final
        # A daemon hook can be invoked elsewhere without cwd. Recovery must
        # stay in the selected project, even after the tmux server is gone.
        saved_folder = next(row["folder"] for row in final if row["backend"] == "tmux")
        assert saved_folder == str(projects[1]), (saved_folder, str(projects[1]))
        selected = next(row["id"] for row in final if row["backend"] == "pty")
        # Race two independent processes after losing tmux. Only one host may start.
        before = set(state.glob("*/lane.json"))
        attempts = [subprocess.Popen(archive + ["--resume", selected], env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
        for attempt in attempts:
            attempt.communicate(timeout=10)
        assert sorted(attempt.returncode for attempt in attempts) == [0, 1]
        assert len(set(state.glob("*/lane.json")) - before) == 1
        recovered = until(lambda: lane_in(workspace, "gallery"), lambda lane: lane.get("state") == "idle")
        assert recovered["conversation"] == gallery["conversation"] and recovered["terminal"] != starts["terminal"]
        pending = workspace.get("/api/recovery")
        assert [(row["backend"], row["receiptKey"], row["available"]) for row in pending] == [
            ("tmux", started_tmux["conversation"], False),
        ], pending
        # Replay the same hook stream as the tmux suite through the running host.
        path = state / recovered["terminal"][4:]
        session = json.loads((path / "status.json").read_text())["session"]
        hook_env = dict(env, PITWALL_PTY_SOCKET=str(path / "tty"), PITWALL_PTY_HOST=str(HOST))
        native_trace, completion = replay_turns(workspace, recovered, hook_env, session, state)
        assert native_trace == tmux_trace, (native_trace, tmux_trace)
        target = dict(lane=recovered["terminal"], conversation=recovered["conversation"])
        workspace.post("lane/complete-review", dict(target, result="1:1"), 409)
        assert lane_in(workspace, "gallery")["review"] == completion
        workspace.post("lane/complete-review", dict(target, result=completion))
        assert not lane_in(workspace, "gallery")["unread"]
        assert (state.parent / "prompt-launches").read_text().splitlines() == ["launched"]


def test_dashboard(env, state, project):
    import fcntl
    import select
    import struct
    import termios
    sys.path.insert(0, str(ROOT / "lib"))
    from pitwall_pty import PtyLanes, safe_screen

    from pitwall_terminal import split_keys
    assert split_keys(b"abc\x14", b"\x14") == (b"abc", b"\x14", False)
    assert split_keys(b"\x14\x14t", b"\x14") == (b"\x14t", b"", False)
    assert split_keys(b"\x14 ", b"") == (b"\x14 ", b"", False)
    assert split_keys(b"\x14x", b"\x14") == (b"\x14x", b"", False)
    assert safe_screen("\033]52;c;secret\a\033[6n\033[32mOK") == "\033[32mOK"
    private = state.parent / "standalone"
    private.mkdir()
    settings = private / "pitwall/settings"
    settings.mkdir(parents=True)
    (settings / "keyboard-layout").write_text("colemak\n")
    trap = private / "tmux"
    trap.write_text('#!/bin/sh\ntouch "$XDG_STATE_HOME/tmux-called"\nexit 1\n')
    trap.chmod(0o700)
    env = dict(env, TERM="xterm-256color", XDG_STATE_HOME=str(private), PITWALL_FEATURE_USAGE="on",
               PITWALL_TERMINAL_PREFIX="C-t", XDG_CONFIG_HOME=str(private),
               PATH=f"{private}{os.pathsep}{env['PATH']}")
    for key in ("TMUX", "TMUX_PANE", "PITWALL_FROM_ISLAND"):
        env.pop(key, None)
    api = PtyLanes(private / "lanes", HOST)
    target = api.start(dict(name="gallery", workspace="studio"), str(project), api.agent(env), str(uuid4()), env)
    row = until(lambda: api.row(target), lambda r: r["state"] == "idle")
    stream = "a" * 43
    api.action(row, "attach", stream=stream)
    master, slave = os.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    saved = termios.tcgetattr(slave)
    command = [ROOT / "bin/pitwall", "dash", "--pty-state", api.directory, "--pty-host", HOST]
    process = subprocess.Popen(command, env=env, cwd=project, stdin=slave, stdout=slave, stderr=slave)

    def see(text):
        output = b""
        end = time.monotonic() + 5
        while text not in output and time.monotonic() < end:
            if select.select([master], [], [], 0.1)[0]:
                output += os.read(master, 16384)
        assert text in output, (text, output[-500:])

    try:
        see(b"Codex fixture ready")
        os.write(master, b"missing")
        see(b"No matches")
        os.write(master, b"\x1b")
        see(b"gallery")
        os.write(master, b"\r")
        see(b"In use elsewhere")
        api.action(row, "frame", stream=stream)
        api.action(row, "detach", stream=stream)
        os.write(master, b"\033OC")
        see(b"favorite")
        os.write(master, b"*")
        until(lambda: api.row(target), lambda r: r["favorite"])
        os.write(master, b"\r")
        see(b"\033[?2004")
        os.write(master, b"hello\r")
        see(b"Gallery received hello")
        os.write(master, b"\x14")
        time.sleep(0.2)
        os.write(master, b" ")
        see(b"Lanes")
        see(b"Codex fixture ready")
        for chord in (b"\x14t", b"\x1d"):
            os.write(master, b"\r")
            see(b"\033[?2004")
            os.write(master, chord)
            see(b"Lanes")
            see(b"Codex fixture ready")
        api.action(row, "event", event="UserPromptSubmit", turn="first")
        api.action(row, "event", event="Stop", turn="first")
        see(b"unread")
        os.write(master, b"\033OC")
        see(b"k mark read")
        api.action(row, "event", event="UserPromptSubmit", turn="second")
        api.action(row, "event", event="Stop", turn="second")
        os.write(master, b"k")
        see(b"no longer available")
        see(b"unread")
        assert api.row(target)["unread"]
        os.write(master, b"\033OC")
        see(b"k mark read")
        os.write(master, b"k")
        until(lambda: api.row(target), lambda r: not r["unread"])
        os.write(master, b"\033OC")
        see(b"a new lane")
        os.write(master, b"a")
        see(b"Start Codex?")
        os.write(master, b"y")
        see(b"Codex fixture ready")
        os.write(master, b"exit\r")
        see(b"Lanes")
        os.write(master, b"\t")
        see(b"Enter resume")
        os.write(master, b"\r")
        see(b"Resume saved")
        os.write(master, b"\x1b")
        see(b"Tab views")
        os.write(master, b"\x1b")
        see(b"\033[?1049l")
        assert process.wait(timeout=4) == 0
        restored = termios.tcgetattr(slave)
        # Darwin sets PENDIN when returning to canonical input.
        restored[3] &= ~getattr(termios, "PENDIN", 0)
        assert restored == saved
        assert not (private / "tmux-called").exists()
        assert len(api.lanes()) == 2 and api.row(target)["pane_pid"]
        events = [e for log in (private / "pitwall/features").glob("*.log") for e in log.read_text().splitlines()]
        for key in ("pty-dashboard", "pty-search", "pty-favorite", "pty-busy", "pty-mark-read"):
            assert events.count(key) == 1, events
        assert all(e.startswith("pty-") and "hello" not in e and "missing" not in e for e in events)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)
        os.close(slave)
        api.action(row, "takeover")
        api.action(row, "attach", stream=stream)
        api.action(row, "input", text="exit\r", stream=stream)
        until(lambda: api.row(target), lambda r: r["state"] == "gone")


def test_host_counts(env, state, project):
    from sys import path
    path.insert(0, str(ROOT / "lib"))
    from pitwall_pty import PtyLanes

    lanes = PtyLanes(state, HOST)
    for enabled in ("off", "on"):
        scoped = dict(env, PITWALL_FEATURE_USAGE=enabled, XDG_STATE_HOME=str(state.parent / enabled))
        target = lanes.start({"name": "private", "workspace": "test"}, str(project), lanes.agent(scoped),
                             str(uuid4()), scoped, prompt="never save this prompt")
        row = until(lambda: lanes.row(target), lambda x: x["state"] == "idle")
        stream = "a" * 43
        lanes.action(row, "attach", stream=stream)
        lanes.action(row, "frame", stream=stream)
        lanes.action(row, "detach", stream=stream)
        for event in ("UserPromptSubmit", "PreToolUse", "Stop", "Stop"):
            lanes.action(row, "event", event=event, turn="first")
        assert lanes.row(target)["unread"]
        lanes.action(row, "attach", stream=stream)
        lanes.action(row, "input", stream=stream, text="exit\r")
        until(lambda: lanes.row(target), lambda x: x["state"] == "gone")
        folder = Path(scoped["XDG_STATE_HOME"]) / "pitwall/features"
        counts = [event for log in sorted(folder.glob("*.log")) for event in log.read_text().splitlines()]
        expected = ["pty-start", "pty-idle", "pty-attach", "pty-detach", "pty-working", "pty-done",
                    "pty-attach", "pty-exit"]
        assert counts == (expected if enabled == "on" else []), counts


with tempfile.TemporaryDirectory(prefix="pw-pty-", dir="/tmp") as directory:
    env, state, projects, tmux = prepare(directory)
    try:
        test_dashboard(env, state, projects[0])
        test_reconnect(env, state, projects, tmux)
        test_host_counts(env, state, projects[0])
    finally:
        subprocess.run(tmux + ["kill-server"], env=env, capture_output=True)
        for marker in state.glob("*/host.pid"):
            try:
                if (marker.parent / "tty").is_socket():
                    os.kill(int(marker.read_text()), signal.SIGTERM)
            except ProcessLookupError:
                pass
print("Standalone dashboard, local PTY launch, scope, isolation, request guard, resize, reattach and crash recovery passed.")
