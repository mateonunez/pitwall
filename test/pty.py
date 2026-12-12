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
SESSION = "12345678-9abc-4def-8abc-123456789abc"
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
def serve(env, state, scopes, port=0):
    command = [str(ROOT / "bin/pitwall"), "mobile", "--control", "--pty-host", str(state.parent / "host"),
               "--pty-state", str(state), "--port", str(port)]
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
event() {{ printf '{{"session_id":"%s","turn_id":"%s"}}' "$session" "${{turn:-}}" | {shlex.quote(str(ROOT / 'bin/pitwall-hook'))} "$1" codex; }}
session={SESSION}
[ "${{1:-}}" = --no-daemon ]
shift
[ "${{1:-}}" != -- ] || printf 'First prompt <%s>\\n' "$2"
[ "${{1:-}}" != resume ] || {{ [ "$2" = "$session" ]; printf 'Restored exact session\\n'; }}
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


def test_reconnect(env, state, projects, tmux):
    with serve(env, state, projects[:2]) as workspace:
        port = workspace.port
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
    with serve(env, state, projects[:2], port=port) as workspace:
        reopened = lane_in(workspace, "gallery")
        assert reopened["terminal"] == gallery["terminal"]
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
        assert ended.get("terminal") is None and ended["resume"] == gallery["terminal"]
        assert lane_in(workspace, "design")["terminal"] == design["terminal"]
        workspace.post("terminal/input", old_input, 409)
        resume = str(uuid4())
        workspace.post("lane/resume-local", dict(identity, request=resume))
        workspace.post("lane/resume-local", dict(identity, request=resume))
        starts = until(lambda: workspace.get("/api/launch/progress?request=" + resume), lambda value: value["state"] == "ready")
        assert starts["terminal"] != gallery["terminal"] and starts["conversation"] == gallery["conversation"]
        restored = until(lambda: workspace.preview(starts)["output"], lambda text: "Restored exact session" in text)
        assert "First prompt" not in restored and "input from the crashed terminal" not in restored
        workspace.post("terminal/input", dict(old_input, lane=starts["terminal"]), 409)
        workspace.post("lane/resume-local", dict(identity, request=str(uuid4())), 409)
        with workspace.stream(starts) as response:
            live = read_event(response)
            workspace.post("terminal/input", dict(lane=starts["terminal"], stream=live["stream"], sequence=1, input="exit\r"))
        until(lambda: lane_in(workspace, "gallery"), lambda lane: lane.get("state") == "gone")
        subprocess.run(tmux + ["kill-server"], env=env, check=True)
        assert [lane["name"] for lane in workspace.lanes()] == ["gallery"]
        assert workspace.get("/api/health")["workspace"] == "ready"


with tempfile.TemporaryDirectory(prefix="pw-pty-", dir="/tmp") as directory:
    env, state, projects, tmux = prepare(directory)
    try:
        test_reconnect(env, state, projects, tmux)
    finally:
        subprocess.run(tmux + ["kill-server"], env=env, capture_output=True)
        for marker in state.glob("*/host.pid"):
            try:
                if (marker.parent / "tty").is_socket():
                    os.kill(int(marker.read_text()), signal.SIGTERM)
            except ProcessLookupError:
                pass
print("Local PTY launch, scope, isolation, request guard, resize, reattach and crash recovery passed.")
