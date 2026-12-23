import http.client
import json
import os
import selectors
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import ExitStack, closing, contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from runpy import run_path
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlsplit


CLI = Path(__file__).resolve().parents[1] / "bin/pitwall"
LOGIN = "viewer@example.test"
mobile = run_path(str(CLI.parent.parent / "lib/pitwall_mobile.py"))
validate_subscription = mobile["valid_subscription"]
assert mobile["input_bytes"]("one\r\ntwo\nthree", True) == (b"\x1b[200~one\rtwo\rthree\x1b[201~", True)


subscription = {"endpoint": "https://web.push.apple.com/example", "keys": {"p256dh": "A" * 87, "auth": "B" * 22}}
assert validate_subscription(subscription) == subscription
for rejected in ("http://web.push.apple.com/example", "https://127.0.0.1/example",
                 "https://web.push.apple.com@localhost/example", "https://web.push.apple.com.example.test/example",
                 "https://web.push.apple.com:444/example"):
    try:
        validate_subscription(dict(subscription, endpoint=rejected))
    except ValueError:
        continue
    raise AssertionError(f"Untrusted push endpoint accepted: {rejected}")

def check_review_projection():
    commit, tree = "a" * 40, "b" * 40
    before = "c" * 40
    after = {"projection": {"title": "CI checks", "id": "checks"},
             "provenance": {"definitionDigest": "definition", "revision": {"kind": "commit", "dirty": False, "commit": commit},
                            "execution": {"tree": tree}},
             "extraction": {"entities": [{"id": "job", "kind": "job", "label": "Island",
                                          "evidence": [{"source": "checks.yml"}]}], "relationships": []}}
    base = {"projection": after["projection"],
            "provenance": {"definitionDigest": "definition",
                           "revision": {"kind": "commit", "dirty": False, "commit": before},
                           "execution": {"tree": tree}},
            "extraction": {"entities": [], "relationships": []}}
    document = {"format": "projections.comparison", "version": 0, "before": base, "after": after,
                "comparison": {"changes": [{"collection": "entities", "status": "added",
                                            "before": [], "after": ["job"]}]}}
    read = mobile["projection_summary"].__globals__
    with patch.dict(read, read_command=lambda cmd, env: f"{cmd[-2].split('^')[0]}\n{tree}\n"):
        summary = mobile["projection_summary"](document, ["git"], {})
        assert summary == {"title": "CI checks", "before": before, "after": commit, "truncated": False,
                           "changes": [{"label": "Island", "kind": "job", "status": "added", "files": ["checks.yml"]}]}
    with patch.dict(read, read_command=lambda cmd, env: "not-the-tree"):
        try:
            mobile["projection_summary"](document, ["git"], {})
        except ValueError as error:
            assert "lane repository" in str(error)
        else:
            raise AssertionError("attached a comparison with a different tree")


def check_projection_viewer():
    import base64
    import gzip
    import hashlib

    sample = {side: {"provenance": {"execution": {}}} for side in ("before", "after")}
    data = json.dumps(sample, sort_keys=True, separators=(",", ":")).encode()
    payload = base64.b64encode(gzip.compress(data))
    before = b'<script type="application/json" id="projections-export">{"document":"'
    after = b'"}</script><script type="module" nonce="' + b"f" * 32 + b'">/* bundled viewer */</script>'
    html = before + payload + after
    digest = hashlib.sha256((before + after).replace(b"f" * 32, b"0" * 32)).hexdigest()
    namespace = mobile["viewer_parts"].__globals__
    with patch.dict(namespace, VIEWER_DIGEST=digest, VIEWER_SAMPLE_DIGEST=hashlib.sha256(data).hexdigest()):
        assert mobile["viewer_parts"](html) == (before, payload, after)
        for changed in (html.replace(b"bundled", b"modified"),
                        before + base64.b64encode(gzip.compress(b"{}")) + after):
            try:
                mobile["viewer_parts"](changed)
            except ValueError:
                pass
            else:
                raise AssertionError("an untrusted viewer or example was accepted")


check_review_projection()
check_projection_viewer()


def check_review_views():
    evidence = mobile["result_evidence"]
    row = {"folder": str(CLI.parent)}
    comparison = {"id": "attached", "before": "old-commit", "after": "new-commit", "changes": []}

    def git_output(command, env):
        if "status" in command:
            return "MM source.txt\0"
        if "--name-status" in command:
            return "M\0source.txt\0"
        if "rev-parse" in command:
            return row["folder"] + "\n"
        if "--cached" in command:
            return "-base\n+staged\n"
        assert "diff" in command and "HEAD" not in command
        return "-staged\n+base\n"

    with patch.dict(evidence.__globals__, {
        "scoped_result": lambda *args: row,
        "review_git": lambda *args: (["git"], {}),
        "read_review_projection": lambda *args: comparison,
        "read_command": git_output,
    }):
        args = (None, {}, "terminal", "result", "conversation")
        working = evidence(*args)
        assert "projection" not in working and working["files"][0]["status"] == "MM"
        assert evidence(*args, automatic=True)["projection"]["id"] == "attached"
        assert evidence(*args, file="source.txt")["diff"] == "-base\n+staged\n-staged\n+base\n"


check_review_views()


def check_push_recovery(directory):
    Push = mobile["AttentionPush"]
    endpoint = subscription["endpoint"]
    args = SimpleNamespace(workspace=None, root=[], exact_root=[])
    row = dict(id="%1", server="42:100", pane_pid="480", since=101,
               state="asking", display_state="asking", unread=False, failed=False, monitoring=False, request="101.11")
    file = Path(directory) / "subscriptions.json"
    file.write_text(json.dumps({endpoint: subscription}))
    delivered = []

    def sender(status=201):
        watcher = Push.__new__(Push)
        watcher.file = file
        watcher.key = Path(directory) / "unused.pem"
        watcher.lock = Lock()
        watcher.retry_at = {}
        watcher.testing = set()
        watcher.origin = "https://pitwall.example.test"
        watcher.session = None
        watcher.error = OSError

        def send(item, payload, **_):
            assert item["endpoint"] == endpoint
            delivered.append(json.loads(payload))
            return SimpleNamespace(status_code=status)

        watcher.send = send
        return watcher

    with patch.dict(Push.watch_once.__globals__, read_lanes=lambda *_: [row]):
        initial = sender()
        initial.watch_once(args, {})
        assert len(delivered) == 1
        assert delivered[0]["web_push"] == 8030
        assert "lane=" in delivered[0]["path"]
        assert "request=101.11" in delivered[0]["path"]
        assert delivered[0]["notification"]["navigate"].startswith(initial.origin + "/?")
        sender().watch_once(args, {})
        assert len(delivered) == 1, "server restart repeated an accepted alert"
        row["request"] = "101.12"
        failing = sender(503)
        failing.watch_once(args, {})
        failing.watch_once(args, {})
        assert len(delivered) == 2, "an unavailable gateway needs backoff"
        fresh = sender()
        fresh.watch_once(args, {})
        assert len(delivered) == 3, "a different request in the same second was lost"
        assert "request=101.12" in delivered[-1]["path"]
        assert fresh.status(subscription)["acceptedAt"]
        assert fresh.test(subscription) == "accepted"
        assert delivered[-1]["tag"] == "pitwall-test" and delivered[-1]["path"] == "/?alerts=1"
        assert fresh.test(subscription) == "wait"
        row.update(state="done", display_state="monitoring", unread=True, monitoring=True, favorite=True, review="101:1")
        fresh.watch_once(args, {})
        assert len(delivered) == 4, "completion alerts are opt-in"
        settings = {"subscription": subscription, "favoriteCompletions": True}
        assert fresh.settings(settings, args, {})["favoriteCompletions"] is True
        fresh.watch_once(args, {})
        assert len(delivered) == 4, "enabling completions alerted for an already unread result"
        row["review"] = "101:2"
        fresh.watch_once(args, {})
        assert len(delivered) == 5
        completion = delivered[-1]
        assert completion["tag"] == "pitwall-completion"
        assert parse_qs(urlsplit(completion["path"]).query) == {
            "filter": ["review"], "mode": ["preview"], "lane": ["%1,42:100,480"], "review": ["101:2"],
        }
        assert completion["notification"]["navigate"] == fresh.origin + completion["path"]
        sender().watch_once(args, {})
        assert len(delivered) == 5, "a completed lane re-alerted after restart"
        row.update(favorite=False, review="101:3")
        fresh.watch_once(args, {})
        assert len(delivered) == 5, "an unstarred lane alerted"
        assert fresh.settings(dict(settings, favoriteCompletions=False), args, {})["favoriteCompletions"] is False
        row.update(favorite=True, review="101:4")
        fresh.watch_once(args, {})
        assert len(delivered) == 5, "disabled completion alerts continued"

        assert fresh.settings(settings, args, {})["favoriteCompletions"] is True
        row["review"] = "101:5"
        def disable_during_read(*_):
            fresh.settings(dict(settings, favoriteCompletions=False), args, {})
            return [row]

        with patch.dict(Push.watch_once.__globals__, read_lanes=disable_during_read):
            fresh.watch_once(args, {})
        assert len(delivered) == 5, "a queued completion ignored the current preference"

        file.write_text(json.dumps({endpoint: subscription}))
        started = Event()
        finish = Event()
        racing = sender()
        send = racing.send

        def slow_send(*args, **kwargs):
            started.set()
            assert finish.wait(3)
            return send(*args, **kwargs)

        racing.send = slow_send
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(racing.test, subscription)
            try:
                assert started.wait(2)
                assert pool.submit(racing.test, subscription).result(timeout=1) == "wait"
            finally:
                finish.set()
            assert first.result(timeout=2) == "accepted"
        assert len(delivered) == 6, "concurrent tests sent more than one alert"


with tempfile.TemporaryDirectory(prefix="pitwall-push-") as directory:
    check_push_recovery(directory)


def check_interrupted_receipt(directory):
    args = SimpleNamespace(tailscale_user=None, origin=None, port=0, workspace=None, root=[], exact_root=[])
    env = {"TMUX": f"{directory}/tmux,0,0", "XDG_STATE_HOME": directory}
    request = "ab12cd34-0000-4000-8000-0123456789ab"
    identity = ("start", "%0,1:1,12", "codex")
    receipts = mobile["RequestReceipts"](args, env)
    attempted = []

    def interrupted():
        attempted.append("started")
        raise KeyboardInterrupt

    try:
        receipts.submit(request, identity, interrupted)
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("the simulated interruption was swallowed")

    reopened = mobile["RequestReceipts"](args, env)
    assert reopened.lookup(request)[0] == 503
    assert reopened.submit(request, identity, lambda: attempted.append("duplicate"))[0] == 503
    assert attempted == ["started"]
    text_request = "ab12cd34-0000-4000-8000-0123456789ac"
    text_identity = ("text", "%0,1:1,12", "S" * 43, 1)
    assert reopened.submit(text_request, text_identity, lambda: None)[0] == 204
    post_restart = mobile["RequestReceipts"](args, env)
    assert post_restart.lookup(text_request, "text")[0] == 204
    assert post_restart.lookup(text_request, "start")[0] == 404
    assert post_restart.submit(text_request, text_identity, lambda: attempted.append("duplicate"))[0] == 204
    assert attempted == ["started"]
    assert reopened.file.stat().st_mode & 0o077 == 0
    reopened.file.write_text("{")
    assert reopened.submit(request, identity, lambda: attempted.append("duplicate"))[0] == 503
    assert attempted == ["started"]


with tempfile.TemporaryDirectory(prefix="pitwall-receipts-") as directory:
    check_interrupted_receipt(directory)


@contextmanager
def preview(env, root, *options, workspace="personal"):
    args = [str(CLI), "mobile", "--port", "0"]
    if root is not None:
        args.extend(("--root", str(root)))
    if workspace:
        args.extend(("--workspace", workspace))
    with subprocess.Popen(args + list(options), env=env, stdout=subprocess.PIPE, text=True) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                assert selector.select(5), "mobile server did not start"
            yield urlsplit(process.stdout.readline().strip().split()[-1]).port
        finally:
            process.terminate()


def get(port, path, headers=(), method="GET", body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.putrequest(method, path, skip_host=any(name == "Host" for name, _ in headers))
        for key, value in headers:
            connection.putheader(key, value)
        if body is not None:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


@contextmanager
def event_stream(port, path, headers=None):
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as connection:
        connection.request("GET", path, headers={"Tailscale-User-Login": LOGIN} if headers is None else headers)
        response = connection.getresponse()
        assert response.status == 200 and response.getheader("Content-Type").startswith("text/event-stream")
        try:
            yield response
        finally:
            if connection.sock:
                connection.sock.shutdown(socket.SHUT_RDWR)
            response.close()


def event_data(response):
    for line in iter(response.readline, b""):
        if line.startswith(b"data: "):
            return json.loads(line[6:])
    return None


def event(port, path, headers=None):
    with event_stream(port, path, headers) as response:
        return event_data(response)


with tempfile.TemporaryDirectory(prefix="pitwall-mobile-", dir="/tmp") as directory:
    temp = Path(directory).resolve()
    allowed = temp / "project #1's folder"
    outside = temp / "project-other"
    nested = outside / "nested"
    allowed.mkdir()
    nested.mkdir(parents=True)
    tmux_socket = temp / "tmux"
    env = dict(os.environ, HOME=directory, XDG_STATE_HOME=directory,
               XDG_CONFIG_HOME=directory, XDG_DATA_HOME=directory, TMUX=f"{tmux_socket},0,0")

    def tmux(*args, check=True):
        return subprocess.run(["tmux", "-S", str(tmux_socket), "-f", "/dev/null", *args], env=env,
                              check=check, capture_output=True, text=True).stdout.strip()

    def start_fixture():
        tmux("new-session", "-d", "-s", "personal", "-n", "waiting", "-c", str(allowed),
             "stty -echo; printf '\\033[31mpitwall test terminal\\033[0m\\n'; "
             "while IFS= read -r line; do printf 'RECEIVED:%s\\n' \"$line\"; done")

    with preview(env, allowed, "--socket", str(tmux_socket), workspace=None) as port:
        status, body = get(port, "/api/health")
        assert status == 503 and json.loads(body)["workspace"] == "tmux-unavailable"
        status, body = get(port, "/api/snapshot")
        unavailable_build = json.loads(body)["uiBuild"]
        assert status == 503 and len(unavailable_build) == 16
        assert f'<meta name="pitwall-ui" content="{unavailable_build}">'.encode() in get(port, "/")[1]
        start_fixture()
        status, body = get(port, "/api/health")
        assert status == 503 and json.loads(body)["workspace"] == "pitwall-not-loaded"
        tmux("set", "-g", "@pitwall-state-fmt", "#{@pitwall_state}")
        assert get(port, "/api/health")[0] == 200 and get(port, "/api/snapshot")[0] == 200
    try:
        tmux("set", "-g", "@pitwall-state-fmt", "#{@pitwall_state}")
        tmux("set", "-g", "@pitwall_quota_data", "codex:5h:32:0:ok claude:wk:64:1:ok")
        tmux("new-window", "-d", "-t", "=personal:", "-n", "outside-root", "-c", str(outside), "exec sleep 300")
        tmux("new-window", "-d", "-t", "=personal:", "-n", "nested", "-c", str(nested), "exec sleep 300")
        tmux("new-session", "-d", "-s", "personal-other", "-n", "other-workspace", "-c", str(allowed), "exec sleep 300")
        for target in ("personal:waiting", "personal:outside-root", "personal:nested", "personal-other:other-workspace"):
            tmux("set", "-p", "-t", target, "@pitwall_state", "asking")
            tmux("set", "-p", "-t", target, "@pitwall_harness", "codex")
        tmux("set", "-p", "-t", "personal:waiting", "@pitwall_question", "discard-this-question")
        tmux("set", "-p", "-t", "personal:waiting", "@pitwall_since", "123")
        tmux("set", "-p", "-t", "personal:waiting", "@pitwall_urgent", "1")
        tmux("set", "-p", "-t", "personal-other:other-workspace", "@pitwall_state", "idle")
        expected = [{"name": "waiting", "agent": "codex", "workspace": "personal", "project": "personal", "state": "asking",
                     "unread": False, "since": 123, "urgent": True, "monitoring": False, "favorite": False}]

        with closing(socket.socket()) as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            local_port = occupied.getsockname()[1]
            command = [str(CLI), "mobile", "--check", "--json", "--workspace", "personal",
                       "--root", str(allowed), "--port", str(local_port)]
            preflight = subprocess.run(command, env=env, capture_output=True, check=True, timeout=5)
        assert json.loads(preflight.stdout) == {
            "lanes": 1, "terminal": "off", "alerts": False, "port": local_port, "transport": "loopback",
        }
        explicit = subprocess.run(command + ["--socket", str(tmux_socket)],
                                  env=dict(env, TMUX=f"{temp}/absent-tmux,0,0"), capture_output=True, check=True, timeout=5)
        assert json.loads(explicit.stdout)["lanes"] == 1
        missing = subprocess.run(command + ["--workspace", "missing"], env=env, capture_output=True, timeout=5)
        assert missing.returncode == 1 and not missing.stdout and b"Could not read scoped lanes" in missing.stderr

        with preview(env, allowed) as port:
            status, body = get(port, "/api/snapshot")
            assert status == 200 and json.loads(body)["usage"] == [], body
            assert json.loads(body)["uiBuild"] == unavailable_build, "a restart with the same UI signalled an update"
            assert get(port, "/api/snapshot", [("Host", "example.test")])[0] == 403
            tmux("set", "-w", "-t", "personal:waiting", "@pitwall_managed_origin", "saved-project")
            lane = json.loads(get(port, "/api/snapshot")[1])["lanes"][0]
            assert lane["project"] == "saved-project" and lane["workspace"] == "personal"
            tmux("set", "-wu", "-t", "personal:waiting", "@pitwall_managed_origin")

        alias = temp / "project-link"
        alias.symlink_to(allowed)
        with preview(env, alias) as port:
            alias.unlink()
            alias.symlink_to(outside)
            data = json.loads(get(port, "/api/snapshot")[1])
            assert [lane["name"] for lane in data["lanes"]] == ["waiting"], "changing a symlink widened the running scope"

        with preview(env, allowed) as port:
            moved_scope = allowed.with_name("relocated-project")
            allowed.rename(moved_scope)
            allowed.symlink_to(moved_scope)
            try:
                status, body = get(port, "/api/snapshot")
                assert status == 503 and "lanes" not in json.loads(body), body
            finally:
                allowed.unlink()
                moved_scope.rename(allowed)

        tmux("link-window", "-s", "personal:waiting", "-t", "=personal-other:")
        with preview(env, allowed, workspace=None) as port:
            status, body = get(port, "/api/snapshot")
            data = json.loads(body)
            assert status == 200 and data["workspace"] == "Projects", body
            assert [(lane["name"], lane["state"]) for lane in data["lanes"]] == [
                ("waiting", "asking"), ("other-workspace", "idle"),
            ], body
            assert {lane["project"] for lane in data["lanes"]} == {"personal", "personal-other"}

        with preview(env, allowed, "--exact-root", str(outside), workspace=None) as port:
            status, body = get(port, "/api/snapshot")
            names = {lane["name"] for lane in json.loads(body)["lanes"]}
            assert status == 200 and names == {"waiting", "other-workspace", "outside-root"}, body

        with preview(env, None, "--include-usage", "--tailscale-user", LOGIN, "--terminal", workspace=None) as port:
            data = event(port, "/api/events")
            assert data["workspace"] == "All agents" and len(data["lanes"]) == 4, data
            target = next(lane["terminal"] for lane in data["lanes"] if lane["name"] == "waiting")
            path = "/api/terminal?lane=" + quote(target, safe="")
            assert get(port, path)[0] == 403
            assert "pitwall test terminal" in event(port, path)["output"]
            with event_stream(port, path + "&heartbeat=1") as response:
                assert "pitwall test terminal" in event_data(response)["output"]
                while (line := response.readline()) == b"\n":
                    pass
                assert line == b"event: heartbeat\n", "unchanged terminal output was sent in full"
                assert event_data(response) == {}
            outside_target = next(lane["terminal"] for lane in data["lanes"] if lane["name"] == "outside-root")
            tmux("set", "-p", "-t", "personal:waiting", "@pitwall_state", "done")
            read_only = json.loads(get(port, "/api/snapshot", [("Tailscale-User-Login", LOGIN)])[1])
            result = next(lane for lane in read_only["lanes"] if lane["terminal"] == target)
            assert not read_only["control"] and result["review"] == "123:0"
            tmux("set", "-p", "-t", "personal:waiting", "@pitwall_failed", "1")
            failure = json.loads(get(port, "/api/snapshot", [("Tailscale-User-Login", LOGIN)])[1])
            failed = next(lane for lane in failure["lanes"] if lane["terminal"] == target)
            assert failed["state"] == "failed" and failed["unread"] and failed["result"]["outcome"] == "failed"
            tmux("set", "-pu", "-t", "personal:waiting", "@pitwall_failed")
            tmux("set", "-p", "-t", "personal:waiting", "@pitwall_state", "asking")

        with preview(env, allowed, "--tailscale-user", LOGIN, "--terminal") as port:
            assert event(port, "/api/terminal?lane=" + quote(outside_target, safe="")) is None
            assert "pitwall test terminal" in event(port, path)["output"]
            snapshot = json.loads(get(port, "/api/snapshot", [("Tailscale-User-Login", LOGIN)])[1])
            assert snapshot["lanes"][0]["question"] == "discard-this-question" and not snapshot["control"]
            snapshot_path = path.replace("/api/terminal?", "/api/terminal/preview?")
            assert get(port, snapshot_path)[0] == 403
            status, body = get(port, snapshot_path, [("Tailscale-User-Login", LOGIN)])
            assert status == 200 and "pitwall test terminal" in json.loads(body)["output"]
            assert get(port, "/api/terminal/preview?lane=" + quote(outside_target, safe=""),
                       [("Tailscale-User-Login", LOGIN)])[0] == 404
            assert get(port, "/api/lane/review", [("Tailscale-User-Login", LOGIN)], "POST", b"{}")[0] == 404
            assert get(port, "/api/lane/favorite", [("Tailscale-User-Login", LOGIN)], "POST", b"{}")[0] == 404

        origin = "https://pitwall.example.test:8443"
        with preview(env, allowed, "--control", "--tailscale-user", LOGIN, "--origin", origin) as port:
            authorized = [("Tailscale-User-Login", LOGIN)]
            status, body = get(port, "/api/control", authorized)
            assert status == 200 and get(port, "/api/control")[0] == 403
            token = json.loads(body)["token"]
            headers = authorized + [("Origin", origin), ("X-Pitwall-Control", token),
                                    ("Content-Type", "application/json")]
            def action(path, payload):
                return get(port, "/api/lane/" + path, headers, "POST", json.dumps(payload).encode())

            assert get(port, "/api/bookmarks", authorized)[0] == 404
            assert action("bookmark", {"action": "save", "name": "out-of-scope"})[0] == 404
            agents = temp / "agents"
            agents.mkdir()
            marker = temp / "started-agents"
            executable = agents / "codex"
            executable.write_text(f'#!/bin/sh\nprintf "%s\\n" "$PWD" >> "{marker}"\nexec /bin/sleep 300\n')
            executable.chmod(0o700)
            tmux("set-environment", "-g", "PATH", str(agents) + os.pathsep + env["PATH"])
            start = {"lane": target, "agent": "codex", "request": "ab12cd34-0000-4000-8000-0123456789ab"}
            start_receipt = {"request": start["request"]}
            assert action("request-status", start_receipt)[0] == 404
            assert not marker.exists()
            assert get(port, "/api/lane/request-status", authorized, "POST", json.dumps(start_receipt).encode())[0] == 403
            assert action("start", dict(start, agent="sh"))[0] == 400
            outside_request = "ab12cd34-0000-4000-8000-0123456789ac"
            assert action("start", dict(start, lane=outside_target, request=outside_request))[0] == 409
            assert action("request-status", {"request": outside_request})[0] == 409
            assert action("start", start)[0] == action("start", start)[0] == 204
            assert action("request-status", start_receipt)[0] == 204
            lines = []
            for _ in range(100):
                if marker.exists() and (lines := marker.read_text().splitlines()):
                    break
                time.sleep(0.05)
            assert lines == [str(allowed)], (lines, tmux("list-panes", "-a", "-F", "#{pane_id} #{pane_current_command}"))
            created = tmux("list-panes", "-a", "-F", "#{pane_id}\t#{pane_current_command}").splitlines()
            new_pane = next(line.split("\t")[0] for line in created if line.split("\t")[0] not in (
                target.split(",")[0], outside_target.split(",")[0],
                tmux("display", "-p", "-t", "personal:nested", "#{pane_id}"),
                tmux("display", "-p", "-t", "personal-other:other-workspace", "#{pane_id}"),
            ))
            tmux("kill-pane", "-t", new_pane)

            saved = temp / "pitwall" / "lanes"
            saved.mkdir(parents=True, exist_ok=True)
            server = tmux("display", "-p", "#{pid}")
            stamp = str(int(time.time()))
            record = saved / "saved-session"
            def saved_record(path, workspace):
                return "\t".join(("fixture", "saved-session", str(path), workspace, "9", "previous-agent",
                                  "0", server, stamp)) + "\n"
            tmux("set", "-g", "@pitwall-resume-fixture", "printf 'RESUMED %s\\n' '{id}'; sleep 300")
            record.write_text(saved_record(allowed, "personal"))
            assert get(port, "/api/recovery")[0] == 403
            status, recovery = get(port, "/api/recovery", authorized)
            assert status == 200 and b"saved-session" not in recovery and str(allowed).encode() not in recovery
            choice = json.loads(recovery)[0]
            assert choice["name"] == "previous-agent"
            record.write_text(saved_record(outside, "personal"))
            assert json.loads(get(port, "/api/recovery", authorized)[1]) == []
            assert action("restore", {"saved": choice["id"]})[0] == 409
            record.write_text(saved_record(allowed, "personal-other"))
            assert json.loads(get(port, "/api/recovery", authorized)[1]) == []
            record.write_text(saved_record(allowed, "personal"))
            resume = {"saved": choice["id"], "request": "ab12cd34-0000-4000-8000-0123456789ad"}
            assert action("restore", dict(resume, **start_receipt))[0] == 409
            assert action("restore", resume)[0] == 204
            assert action("request-status", {"request": resume["request"]})[0] == 204
            assert action("restore", resume)[0] == 204
            assert action("restore", {"saved": choice["id"]})[0] == 409
            assert tmux("list-windows", "-t", "personal:", "-F", "#{window_name}").splitlines().count("previous-agent") == 1
            tmux("kill-window", "-t", "personal:previous-agent")
            record.unlink()

            tmux("set", "-g", "@pitwall-resume-codex", "printf 'RESUMED %s\\n' '{id}'; sleep 300")
            for sid, reconnect in (("matching-session", "matching-session"), ("reserved-session", "different-session")):
                # Only the matching SessionStart can turn a dispatch into an openable lane.
                (saved / sid).write_text("\t".join(("codex", sid, str(allowed), "personal", "9", sid,
                                                       "0", server, stamp)) + "\n")
                archived = json.loads(get(port, "/api/recovery", authorized)[1])
                choice = next(row for row in archived if row["name"] == sid)
                progress = "/api/recovery/progress?key=" + choice["receiptKey"]
                assert get(port, progress)[0] == 403
                assert get(port, "/api/recovery/progress?key=invalid", authorized)[0] == 400
                assert action("restore", {"saved": choice["id"]})[0] == 204
                pane = tmux("display", "-p", "-t", "personal:" + sid, "#{pane_id}")
                state = json.loads(get(port, progress, authorized)[1])
                assert state == {"state": "starting"}, state
                tmux("set", "-p", "-t", pane, "@pitwall_quota_at", stamp)
                subprocess.run([str(CLI.with_name("pitwall-hook")), "SessionStart", "codex"],
                               env=dict(env, TMUX_PANE=pane), check=True, input=json.dumps({
                                   "session_id": reconnect, "cwd": str(allowed)
                               }), text=True)
                state = json.loads(get(port, progress, authorized)[1])
                if reconnect == sid:
                    resumed_target = tmux("display", "-p", "-t", pane, "#{pane_id},#{pid}:#{start_time},#{pane_pid}")
                    assert state == {"state": "ready", "terminal": resumed_target, "conversation": choice["receiptKey"]}
                    tmux("move-window", "-d", "-s", "personal:" + sid, "-t", "=personal-other:")
                else:
                    assert state == {"state": "starting"}
                    expired = "codex:" + stamp
                    tmux("set", "-p", "-t", pane, "@pitwall_resume_pending", expired)
                    subprocess.run([str(CLI), "_restore-timeout", pane, sid, expired], env=env, check=True)
                state = json.loads(get(port, progress, authorized)[1])
                assert state == {"state": "unconfirmed"}
                tmux("kill-window", "-t", pane)
                (saved / sid).unlink()

            existing_tab = tmux("display", "-p", "-t", "personal:waiting", "#{window_id}")
            index = tmux("display", "-p", "-t", "personal:waiting", "#{window_index}")
            for offset, sid in enumerate(("earlier-id", "later-id")):
                # Both records had this name and position before the current agent reused them.
                data = ("fixture", sid, str(allowed), "personal", index, "waiting", "0", server,
                        str(int(stamp) + offset))
                (saved / sid).write_text("\t".join(data) + "\n")
            status, body = get(port, "/api/recovery", authorized)
            archive = json.loads(body)
            assert status == 200 and [row["updatedAt"] for row in archive] == [int(stamp) + 1, int(stamp)]
            assert action("restore", {"saved": archive[1]["id"]})[0] == 204
            resumed = tmux("list-panes", "-a", "-f", "#{==:#{@pitwall_session},earlier-id}",
                           "-F", "#{window_id}\t#{pane_current_path}")
            restored_tab, restored_dir = resumed.split("\t")
            assert restored_tab != existing_tab and restored_dir == str(allowed), resumed
            assert tmux("display", "-p", "-t", existing_tab, "#{window_panes}") == "1"
            assert len(json.loads(get(port, "/api/recovery", authorized)[1])) == 1
            tmux("kill-window", "-t", restored_tab)
            (saved / "earlier-id").unlink()
            (saved / "later-id").unlink()
            endpoint = "/api/terminal/input"
            frame_path = "/api/terminal/frame?lane=" + quote(target, safe="")
            assert get(port, frame_path, authorized + [("Sec-Fetch-Site", "cross-site")])[0] == 403
            with event_stream(port, frame_path + "&heartbeat=1") as response:
                frame = event_data(response)
                assert frame and frame["bracketedPaste"] is False, frame
                while (line := response.readline()) == b"\n":
                    pass
                assert line == b"event: heartbeat\n", "an idle interactive terminal must show that its stream is live"
                assert event_data(response) == {}
                release = json.dumps({"lane": target, "stream": frame["stream"]}).encode()
                assert get(port, "/api/terminal/release", headers, "POST", release)[0] == 204
            with event_stream(port, frame_path) as response:
                frame = event_data(response)
                assert frame["cols"] >= 40 and frame["rows"] >= 8 and "\x1b[31mpitwall test terminal" in frame["screen"], frame
                text = "; #{} è Ctrl"
                message = {"lane": target, "stream": frame["stream"], "sequence": 1, "input": text + "\r"}
                payload = json.dumps(message).encode()

                def send(literal=False, **changes):
                    route = "/api/terminal/text" if literal else endpoint
                    return get(port, route, headers, "POST", json.dumps(dict(message, **changes)).encode())[0]

                assert get(port, endpoint, headers[1:], "POST", payload)[0] == 403
                assert get(port, endpoint, headers + [("Origin", origin)], "POST", payload)[0] == 403
                assert get(port, endpoint, headers[:-2], "POST", payload)[0] == 403
                assert get(port, endpoint, headers, "POST", b"[]")[0] == 400
                assert send(lane=outside_target) == 409
                assert send(lane=target.rsplit(",", 1)[0] + ",1") == 409
                assert send(stream="A" * 43) == 409
                assert send(sequence=2) == 409
                assert send(sequence=True) == 400
                with ThreadPoolExecutor(max_workers=2) as pool:
                    first, second = pool.submit(send), pool.submit(send)
                    assert first.result() == second.result() == 204
                frame = event_data(response)
                assert frame["screen"].count(f"RECEIVED:{text}") == 1, frame
                insertion = {"sequence": 2, "input": "staged é",
                             "request": "ab12cd34-0000-4000-8000-0123456789ae"}
                assert send(literal=True, **insertion) == 204
                assert send(literal=True, **insertion) == 204
                assert action("request-status", {"request": insertion["request"], "kind": "text"})[0] == 204
                assert action("request-status", {"request": start["request"], "kind": "text"})[0] == 404
                assert action("request-status", {"request": "ab12cd34-0000-4000-8000-0123456789af",
                                                 "kind": "text"})[0] == 404
                raw = subprocess.check_output(["tmux", "-S", str(tmux_socket), "capture-pane", "-p", "-t", "personal:waiting"], env=env)
                assert b"RECEIVED:staged" not in raw
                assert send(sequence=3, input="\r") == 204
                frame = event_data(response)
                assert frame["screen"].count("staged é") == 1 and "RECEIVED:staged é" in frame["screen"], frame
                assert send(sequence=1) == 204
                assert send(sequence=4, input="\x1b[201~", literal=True) == 400
                assert send(sequence=4, input="one\ntwo", literal=True) == 409
                assert send(sequence=4, input="one\ntwo", literal=True) == 409
                assert send(sequence=5, input="\r") == 409
                stored = b"".join(file.read_bytes() for file in (temp / "pitwall" / "mobile-requests").glob("*.json"))
                assert insertion["request"].encode() in stored and b"staged" not in stored
            assert action("request-status", {"request": insertion["request"], "kind": "text"})[0] == 204
            end = time.monotonic() + 4
            while time.monotonic() < end and send() != 409:
                time.sleep(0.1)
            assert send(sequence=5) == 409

            # A pane and its process can stay put while the agent opens another conversation.
            pane = target.split(",", 1)[0]
            tmux("set", "-p", "-t", pane, "@pitwall_session", "previous-conversation")
            status, body = get(port, "/api/snapshot", authorized)
            assert status == 200 and b"previous-conversation" not in body
            previous = next(lane["conversation"] for lane in json.loads(body)["lanes"] if lane["terminal"] == target)
            assert len(previous) == 64
            scope = SimpleNamespace(workspace="personal", root=[str(allowed)], exact_root=[])
            tmux("set", "-p", "-t", pane, "@pitwall_request", "123.11")
            previous_row = mobile["scoped_lane"](scope, env, target)
            approval = frame_path + "&conversation=" + previous + "&request=123.11"
            with event_stream(port, approval) as response:
                frame = event_data(response)
                tmux("set", "-p", "-t", pane, "@pitwall_request", "123.12")
                payload = {"lane": target, "stream": frame["stream"], "sequence": 1, "input": "1"}
                assert get(port, endpoint, headers, "POST", json.dumps(payload).encode())[0] == 409
                assert get(port, approval, authorized)[0] == 404
                tmux("set", "-p", "-t", pane, "@pitwall_session", "replacement-conversation")
                try:
                    mobile["terminal_input"](scope, env, previous_row, b"wrong-conversation", False)
                except ValueError:
                    pass
                else:
                    raise AssertionError("The tmux command accepted a conversation that changed after lookup")
                stale = {"lane": target, "stream": frame["stream"], "sequence": 1, "input": "wrong-conversation\r"}
                assert get(port, endpoint, headers, "POST", json.dumps(stale).encode())[0] == 409
                assert get(port, frame_path + "&conversation=" + previous, authorized)[0] == 404
                assert action("takeover", {"lane": target, "conversation": previous})[0] == 409
                assert action("favorite", {"lane": target, "conversation": previous, "favorite": False})[0] == 409
                assert action("favorite", {"lane": target, "favorite": False})[0] == 409
                assert action("start", {"lane": target, "conversation": previous, "agent": "codex",
                                         "request": "ab12cd34-0000-4000-8000-0123456789bb"})[0] == 409
            tmux("set", "-pu", "-t", pane, "@pitwall_request")
            body = get(port, "/api/snapshot", authorized)[1]
            assert b"replacement-conversation" not in body
            current = next(lane["conversation"] for lane in json.loads(body)["lanes"] if lane["terminal"] == target)
            assert current != previous
            with event_stream(port, frame_path + "&conversation=" + current) as response:
                frame = event_data(response)
                assert "wrong-conversation" not in frame["screen"]
                release = json.dumps({"lane": target, "stream": frame["stream"]}).encode()
                assert get(port, "/api/terminal/release", headers, "POST", release)[0] == 204
            tmux("set", "-pu", "-t", pane, "@pitwall_session")

            takeover_route = "/api/lane/takeover"
            with event_stream(port, frame_path) as original:
                first_stream = event_data(original)["stream"]
                with event_stream(port, frame_path) as denied:
                    assert denied.readline() == b"event: busy\n"
                takeover = json.dumps({"lane": target}).encode()
                assert get(port, takeover_route, headers[:-2], "POST", takeover)[0] == 403
                assert get(port, takeover_route, headers, "POST", json.dumps({"lane": outside_target}).encode())[0] == 409
                assert get(port, takeover_route, headers, "POST", takeover)[0] == 204
                assert any(line == b"event: revoked\n" for line in iter(original.readline, b""))
                with event_stream(port, frame_path) as replacement:
                    second_stream = event_data(replacement)["stream"]
                    assert second_stream != first_stream
                    stolen = dict(message, stream=first_stream, sequence=1)
                    assert get(port, endpoint, headers, "POST", json.dumps(stolen).encode())[0] == 409
                    release = "/api/terminal/release"
                    body = json.dumps({"lane": target, "stream": second_stream}).encode()
                    assert get(port, release, headers[:-2], "POST", body)[0] == 403
                    stale = json.dumps({"lane": target, "stream": first_stream}).encode()
                    assert get(port, release, headers, "POST", stale)[0] == 204
                    with event_stream(port, frame_path) as denied:
                        assert denied.readline() == b"event: busy\n"
                    assert get(port, release, headers, "POST", body)[0] == 204
                    assert any(line == b"event: revoked\n" for line in iter(replacement.readline, b""))

            review_route = "/api/lane/review"

            review_conversation = ""
            def review(revision, lane=target, request_headers=headers):
                body = json.dumps({"lane": lane, "review": revision, "conversation": review_conversation}).encode()
                return get(port, review_route, request_headers, "POST", body)[0]

            pane = target.split(",")[0]
            favorite_route = "/api/lane/favorite"

            def favorite(value, lane=target, request_headers=headers):
                body = json.dumps({"lane": lane, "favorite": value}).encode()
                return get(port, favorite_route, request_headers, "POST", body)[0]

            assert favorite(True, request_headers=headers[1:]) == 403
            assert favorite(True, request_headers=headers[:-2]) == 403
            assert favorite(1) == 400
            assert favorite(True, lane=outside_target) == 409
            assert favorite(True) == favorite(True) == 204
            assert tmux("display", "-p", "-t", pane, "#{@pitwall_favorite} #{@pitwall_state}") == "1 asking"
            assert json.loads(get(port, "/api/snapshot", authorized)[1])["lanes"][0]["favorite"] is True
            assert favorite(False) == 204
            tmux("set", "-p", "-t", pane, "@pitwall_favorite", "1")
            assert json.loads(get(port, "/api/snapshot", authorized)[1])["lanes"][0]["favorite"] is True
            tmux("set", "-p", "-t", pane, "@pitwall_favorite", "0")

            sibling = tmux("split-window", "-dP", "-t", pane, "-F", "#{pane_id}", "exec sleep 300")
            tmux("set", "-p", "-t", sibling, "@pitwall_state", "done")
            assert review("123:0") == 409
            tmux("set", "-p", "-t", pane, "@pitwall_state", "done")
            tmux("set", "-p", "-t", pane, "@pitwall_monitors", "1")
            data = json.loads(get(port, "/api/snapshot", authorized)[1])
            unread_lane = next(lane for lane in data["lanes"] if lane["terminal"] == target)
            assert unread_lane["state"] == "monitoring" and unread_lane["unread"] and unread_lane["monitoring"]
            revision = unread_lane["review"]
            assert revision == "123:0", revision
            tmux("set", "-p", "-t", pane, "@pitwall_review_generation", "1")
            assert review(revision) == 409, "a newer result in the same second must stay unread"
            completion_route = "/api/lane/complete-review"

            def complete_result(revision, lane=target, conversation="", request_headers=headers):
                body = json.dumps({"lane": lane, "result": revision, "conversation": conversation}).encode()
                return get(port, completion_route, request_headers, "POST", body)[0]

            assert complete_result("123:0") == 409
            assert complete_result("123:1", lane=outside_target) == 409
            assert complete_result("123:1", request_headers=headers[:-2]) == 403
            assert complete_result("123:1", conversation="9" * 64) == 409
            assert review("123:1", request_headers=headers[1:]) == 403
            assert review("123:1", request_headers=headers[:-2]) == 403
            assert review("123:1", lane=outside_target) == 409
            assert review("123:1; other") == 400
            assert complete_result("123:1") == complete_result("123:1") == 204
            assert review("123:1") == 409
            after_review = json.loads(get(port, "/api/snapshot", authorized)[1])
            seen = next(lane for lane in after_review["lanes"] if lane["terminal"] == target)
            assert seen["state"] == "monitoring" and seen["monitoring"]
            assert seen["unread"] is False and seen["result"]["id"] == "123:1" and seen["result"]["reviewedAt"]
            assert tmux("display", "-p", "-t", pane, "#{@pitwall_state} #{@pitwall_reviewed}") == "idle 1"
            assert tmux("display", "-p", "-t", sibling, "#{@pitwall_state}") == "done"
            tmux("kill-pane", "-t", sibling)
            tmux("set", "-pu", "-t", pane, "@pitwall_monitors")
            hook_env = dict(env, TMUX_PANE=pane)
            hook_input = json.dumps({"session_id": "review-qa", "cwd": str(allowed)})
            tmux("set", "-p", "-t", pane, "@pitwall_session", "review-qa")
            tmux("set", "-g", "@pitwall_quota_at", str(int(time.time())))
            for event_name in ("UserPromptSubmit", "Stop"):
                subprocess.run([str(CLI.parent / "pitwall-hook"), event_name, "codex"], input=hook_input,
                               env=hook_env, check=True, text=True, timeout=5)
            next_result = next(lane for lane in json.loads(get(port, "/api/snapshot", authorized)[1])["lanes"]
                               if lane["terminal"] == target)
            assert next_result["result"]["id"] != seen["result"]["id"], next_result
            assert next_result["result"]["reviewedAt"] is None
            next_id, next_conversation = next_result["result"]["id"], next_result["conversation"]
            assert review(next_id) == 409, "an identified lane requires its conversation"
            review_conversation = next_conversation
            assert complete_result("123:1", conversation=next_conversation) == 409
            still_unread = next(lane for lane in json.loads(get(port, "/api/snapshot", authorized)[1])["lanes"]
                                if lane["terminal"] == target)
            assert still_unread["unread"] and still_unread["result"]["id"] == next_id
            assert still_unread["result"]["reviewedAt"] is None
            assert review(next_id) == 204
            acknowledged = next(lane for lane in json.loads(get(port, "/api/snapshot", authorized)[1])["lanes"]
                                if lane["terminal"] == target)
            assert not acknowledged["unread"] and acknowledged["result"]["id"] == next_id
            assert acknowledged["result"]["reviewedAt"] is None
            evidence_route = (f"/api/review?lane={quote(target, safe='')}&result={quote(next_id, safe='')}"
                              f"&conversation={next_conversation}")
            status, body = get(port, evidence_route, authorized)
            assert status == 200 and json.loads(body)["reason"] == "not-a-worktree", body
            with tempfile.TemporaryDirectory(dir=allowed, prefix="workspace-") as context:
                context = Path(context)
                for name in ("api", "web"):
                    child = context / name
                    subprocess.run(["git", "init", "-q", str(child)], check=True)
                    (child / f"{name}.txt").write_text(f"Change in {name}\n")
                    subprocess.run(["git", "-C", str(child), "add", f"{name}.txt"], check=True)
                subprocess.run(["git", "init", "-q", str(outside)], check=True)
                (context / "escape").symlink_to(outside, target_is_directory=True)
                status, body = get(port, evidence_route, authorized)
                review = json.loads(body)
                assert status == 200 and not review["available"] and not review["files"]
                found = {row["name"]: row["id"] for row in review["repositories"]}
                assert set(found) == {f"{context.name}/api", f"{context.name}/web"}, found
                api_route = evidence_route + "&repository=" + found[f"{context.name}/api"]
                status, body = get(port, api_route, authorized)
                assert status == 200 and json.loads(body)["files"] == [
                    {"status": "A", "name": "api.txt", "preview": True}], body
                status, body = get(port, api_route + "&file=api.txt", authorized)
                assert status == 200 and "+Change in api" in json.loads(body)["diff"], body
                assert get(port, api_route + "&file=web.txt", authorized)[0] == 409
                assert get(port, evidence_route + "&repository=" + "a" * 64, authorized)[0] == 409
            subprocess.run(["git", "init", "-q", str(allowed)], check=True)
            status, body = get(port, evidence_route, authorized)
            assert status == 200 and json.loads(body) == {"available": True, "reason": None, "count": 0, "files": []}, body
            (allowed / "review-example.txt").write_text("Sensitive untracked example")
            (allowed / "tracked-example.txt").write_text("Staged example\n")
            subprocess.run(["git", "-C", str(allowed), "add", "tracked-example.txt"], check=True)
            (allowed / "tracked-example.txt").write_text("Working example\n")
            status, body = get(port, evidence_route, authorized)
            assert status == 200 and json.loads(body)["files"] == [
                {"status": "AM", "name": "tracked-example.txt", "preview": True},
                {"status": "??", "name": "review-example.txt", "preview": False},
            ], body
            diff_route = evidence_route + "&file=tracked-example.txt"
            assert get(port, diff_route)[0] == 403
            status, body = get(port, diff_route, authorized)
            assert status == 200 and "+Staged example" in json.loads(body)["diff"], body
            assert "+Working example" in json.loads(body)["diff"] and not json.loads(body)["truncated"], body
            assert get(port, evidence_route + "&file=review-example.txt", authorized)[0] == 409
            assert get(port, evidence_route + "&file=../tracked-example.txt", authorized)[0] == 409
            assert get(port, diff_route + "&file=other", authorized)[0] == 400
            status, body = get(port, evidence_route + "&automatic=1", authorized)
            assert status == 200 and "projection" not in json.loads(body)
            assert get(port, diff_route + "&automatic=1", authorized)[0] == 400
            attach_route = "/api/lane/review-projection"
            document = {"lane": target, "result": next_id, "conversation": next_conversation,
                        "document": {"format": "not-a-comparison", "version": 0}}
            payload = json.dumps(document).encode()
            assert get(port, attach_route, headers[:-2], "POST", payload)[0] == 403
            status, body = get(port, attach_route, headers, "POST", payload)
            assert status == 409 and "Projections v0" in json.loads(body)["error"], body
            oversize = headers + [("Content-Length", str(1024 * 1024 + 1025))]
            assert get(port, attach_route, oversize, "POST")[0] == 413
            assert get(port, "/projection-example.json", authorized)[0] == 200
            (allowed / "tracked-example.txt").write_text("".join(f"review line {i:04d}\n" for i in range(5000)))
            status, body = get(port, diff_route, authorized)
            assert status == 200 and json.loads(body)["truncated"] and len(json.loads(body)["diff"].encode()) <= 48 * 1024
            subprocess.run([str(CLI.parent / "pitwall-hook"), "UserPromptSubmit", "codex"], input=hook_input,
                           env=hook_env, check=True, text=True, timeout=5)
            assert complete_result(next_id, conversation=next_conversation) == 204
            assert tmux("display", "-p", "-t", pane, "#{@pitwall_state}") == "working"
            tmux("set", "-p", "-t", pane, "@pitwall_state", "asking")

        with preview(env, allowed, "--control", "--tailscale-user", LOGIN, "--origin", origin) as port:
            fresh_token = json.loads(get(port, "/api/control", authorized)[1])["token"]
            assert fresh_token != token
            restarted = next(lane for lane in json.loads(get(port, "/api/snapshot", authorized)[1])["lanes"]
                             if lane["terminal"] == target)
            assert restarted["result"]["id"] == next_id and restarted["result"]["reviewedAt"]
            headers = authorized + [("Origin", origin), ("X-Pitwall-Control", fresh_token),
                                    ("Content-Type", "application/json")]
            windows = tmux("list-windows", "-a", "-F", "#{window_id}")
            for kind, original in (("start", start), ("restore", resume)):
                assert action("request-status", {"request": original["request"]})[0] == 204
                assert action(kind, original)[0] == 204
            assert tmux("list-windows", "-a", "-F", "#{window_id}") == windows
        tmux("set", "-pu", "-t", pane, "@pitwall_session")
        tmux("set", "-p", "-t", pane, "@pitwall_since", "123")
        tmux("set", "-p", "-t", pane, "@pitwall_urgent", "1")

        # A newer request can enter tmux between the window hook's read and acknowledgement.
        shim = temp / "bin"
        shim.mkdir()
        wrapper = shim / "tmux"
        wrapper.write_text(
            '#!/bin/sh\n'
            'if [ "$1" = list-panes ]; then\n'
            '  rows=$("$FIXTURE_TMUX" "$@") || exit\n'
            '  "$FIXTURE_TMUX" set -p -t "$FIXTURE_PANE" @pitwall_state asking\n'
            '  printf "%s\\n" "$rows"\n'
            'else exec "$FIXTURE_TMUX" "$@"; fi\n'
        )
        wrapper.chmod(0o700)
        tmux("set", "-p", "-t", pane, "@pitwall_state", "done")
        subprocess.run([str(CLI), "seen", "personal:waiting"], check=True,
                       env=dict(env, PATH=f"{shim}:{env['PATH']}", FIXTURE_TMUX=shutil.which("tmux"), FIXTURE_PANE=pane))
        assert tmux("display", "-p", "-t", pane, "#{@pitwall_state}") == "asking"
        tmux("set", "-p", "-t", pane, "@pitwall_state", "done")
        subprocess.run([str(CLI), "seen", "personal:waiting"], check=True, env=env)
        assert tmux("display", "-p", "-t", pane, "#{@pitwall_state}") == "idle"
        tmux("set", "-p", "-t", pane, "@pitwall_state", "asking")

        reads = temp / "workspace-reads"
        wrapper.write_text(
            '#!/bin/sh\n'
            'if [ "$1" = list-panes ]; then printf "%s\\n" scan >>"$FIXTURE_READS"; fi\n'
            'exec "$FIXTURE_TMUX" "$@"\n'
        )
        counted = dict(env, PATH=f"{shim}:{env['PATH']}", FIXTURE_TMUX=shutil.which("tmux"), FIXTURE_READS=str(reads))
        with preview(counted, allowed) as port:
            with event_stream(port, "/api/events?heartbeat=1", {}) as first, event_stream(port, "/api/events", {}) as second:
                initial = event_data(first)
                assert initial == event_data(second)
                assert initial["uiBuild"] == unavailable_build
                assert json.loads(get(port, "/api/snapshot?recent=1")[1]) == initial
                assert reads.read_text().splitlines() == ["scan"], "adjacent subscribers duplicated the tmux read"
                tmux("set", "-p", "-t", pane, "@pitwall_state", "working")
                refreshed = json.loads(get(port, "/api/snapshot")[1])
                assert refreshed["lanes"][0]["state"] == "working", "an explicit refresh returned the shared snapshot"
                assert refreshed["epoch"] == initial["epoch"] and refreshed["revision"] > initial["revision"]
                tmux("set", "-p", "-t", pane, "@pitwall_state", "asking")
                returned = event_data(first)
                assert returned["lanes"] == initial["lanes"] and returned["revision"] > refreshed["revision"], (
                    "the stream lost a state that returned to its original value after an explicit refresh"
                )
                while (line := first.readline()) == b"\n":
                    pass
                assert line == b"event: heartbeat\n", "unchanged lanes were sent in full"
                version, sampled = json.loads(first.readline()[6:])
                assert version == returned["revision"] and sampled > returned["updatedAt"]

        with preview(env, allowed, "--terminal") as port:
            snapshot = json.loads(get(port, "/api/snapshot")[1])
            lane = quote(snapshot["lanes"][0]["terminal"], safe="")
            terminal_stream = f"/api/terminal?lane={lane}"
            workspace_stream = "/api/events?heartbeat=1"
            with ExitStack() as streams, ExitStack() as disconnect:
                disconnect.enter_context(event_stream(port, terminal_stream, {}))
                disconnect.enter_context(event_stream(port, workspace_stream, {}))
                for _ in range(3):
                    streams.enter_context(event_stream(port, terminal_stream, {}))
                for _ in range(7):
                    streams.enter_context(event_stream(port, workspace_stream, {}))
                assert get(port, terminal_stream)[0] == 429
                assert get(port, workspace_stream)[0] == 429
                assert get(port, f"/api/terminal/preview?lane={lane}")[0] == 200
                assert get(port, "/api/snapshot?recent=1")[0] == 200
                assert get(port, "/bootstrap.js")[0] == 200
                disconnect.close()
                for route in (terminal_stream, workspace_stream):
                    for _ in range(20):
                        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=1)) as client:
                            client.request("GET", route)
                            with client.getresponse() as response:
                                if response.status == 200:
                                    break
                                assert response.status == 429
                        time.sleep(0.05)
                    else:
                        raise AssertionError(f"Disconnected stream still occupies a slot: {route}")

        recipes = temp / "pitwall" / "up"
        recipes.mkdir(exist_ok=True)
        cold = allowed / "cold project"
        cold.mkdir()
        (recipes / "cold.toml").write_text(f'name = "Cold project"\nworkspace = "cold"\ndir = "{cold}"\n')
        (recipes / "outside.toml").write_text(f'workspace = "outside"\ndir = "{outside}"\n')
        tmux("set-environment", "-g", "PATH", str(agents))
        assert json.loads(subprocess.check_output([str(CLI), "agents", "--json"], env=env)) == [
            {"id": "codex", "label": "Codex"},
        ]
        with preview(env, allowed, "--control", workspace=None) as port:
            data = json.loads(get(port, "/api/launch")[1])
            assert data["agents"] == [{"id": "codex", "label": "Codex"}]
            assert "outside" not in {row["workspace"] for row in data["projects"]}
            choice = next(row for row in data["projects"] if row["workspace"] == "cold")
            assert choice["name"] == "Cold project"
            token = json.loads(get(port, "/api/control")[1])["token"]
            headers = [("Origin", f"http://127.0.0.1:{port}"), ("X-Pitwall-Control", token),
                       ("Content-Type", "application/json")]
            request = "ab12cd34-0000-4000-8000-0123456789ff"
            payload = json.dumps({"request": request, "project": choice["id"], "agent": "codex"}).encode()
            assert "cold" not in tmux("list-sessions", "-F", "#{session_name}").splitlines()
            invalid = json.dumps({"request": "ab12cd34-0000-4000-8000-0123456789fe",
                                  "project": "0" * 64, "agent": "codex"}).encode()
            assert get(port, "/api/lane/start", headers, "POST", invalid)[0] == 409
            assert get(port, "/api/lane/start", headers, "POST", payload)[0] == 204
            assert get(port, "/api/lane/start", headers, "POST", payload)[0] == 204
            pane = tmux("list-panes", "-s", "-t", "=cold", "-F", "#{pane_id}")
            assert pane.startswith("%") and "\n" not in pane
            progress = f"/api/launch/progress?request={request}"
            assert json.loads(get(port, progress)[1]) == {"state": "starting"}
            tmux("set", "-p", "-t", pane, "@pitwall_harness", "codex")
            tmux("set", "-p", "-t", pane, "@pitwall_state", "idle")
            setup = json.loads(get(port, progress)[1])
            assert setup["state"] == "setup" and setup["terminal"].startswith(pane + ",") and setup["conversation"] == ""
            tmux("set", "-p", "-t", pane, "@pitwall_session", "new-project-session")
            confirmed = json.loads(get(port, progress)[1])
            assert confirmed["state"] == "ready" and confirmed["terminal"].startswith(pane + ",")
            assert tmux("display", "-p", "-t", pane, "#{pane_current_path}") == str(cold)
            tmux("kill-session", "-t", "=cold")
        tmux("set-environment", "-g", "PATH", env["PATH"])

        pane = tmux("new-window", "-dP", "-t", "personal:", "-n", "bookmark-fixture",
                    "-c", str(allowed), "-F", "#{pane_id}", "exec sleep 300")
        tmux("set", "-p", "-t", pane, "@pitwall_session", "bookmark-fixture")
        tmux("set", "-p", "-t", pane, "@pitwall_state", "idle")
        tmux("set", "-p", "-t", pane, "@pitwall_harness", "codex")
        tmux("set", "-g", "@pitwall-resume-codex", "printf 'resumed %s\\n' '{id}'")
        with preview(env, None, "--control", workspace=None) as port:
            token = json.loads(get(port, "/api/control")[1])["token"]
            headers = [("Origin", f"http://127.0.0.1:{port}"), ("X-Pitwall-Control", token),
                       ("Content-Type", "application/json")]
            snapshot = json.loads(get(port, "/api/snapshot")[1])
            assert snapshot["bookmarks"]
            lane = next(lane for lane in snapshot["lanes"] if lane["terminal"].startswith(pane + ","))

            def bookmark(payload, request_headers=headers):
                return get(port, "/api/lane/bookmark", request_headers, "POST", json.dumps(payload).encode())

            save = {"action": "save", "name": "web-one", "lane": lane["terminal"], "conversation": lane["conversation"]}
            assert bookmark(save, headers[1:])[0] == 403
            assert bookmark(dict(save, conversation="a" * 64))[0] == 409
            assert bookmark(dict(save, name="../outside"))[0] == 409
            assert bookmark(save)[0] == 200
            assert bookmark({"action": "save", "name": "web-all"})[0] == 200
            assert json.loads(get(port, "/api/bookmarks")[1]) == ["web-all", "web-one"]
            assert bookmark(save)[0] == 409

            def revisions():
                return json.loads(get(port, "/api/bookmarks?revisions=1")[1])

            rename = dict(action="rename", name="web-all", target="later", revision=revisions()["web-all"])
            assert bookmark(dict(rename, target="web-one"))[0] == 409
            assert bookmark(rename)[0] == 200
            assert bookmark(dict(rename, action="delete", name="later"))[0] == 409
            assert bookmark(dict(action="delete", name="later", revision=revisions()["later"]))[0] == 200
            assert list(revisions()) == ["web-one"]
            assert bookmark(dict(action="resume", name="web-one", revision="a" * 64))[0] == 409
            assert bookmark(dict(action="resume", name="web-one", revision=revisions()["web-one"]))[0] == 200
            tmux("kill-pane", "-t", pane)
            status, body = bookmark({"action": "resume", "name": "web-one"})
            assert status == 200 and "1 of 1" in json.loads(body)["message"]
            reopened = tmux("list-panes", "-a", "-f", "#{==:#{@pitwall_session},bookmark-fixture}", "-F", "#{pane_id}")
            assert reopened and reopened != pane and "\n" not in reopened
            tmux("kill-pane", "-t", reopened)

        tailscale = shim / "tailscale"
        tailscale.write_text('#!/bin/sh\n[ "$*" = "serve status --json" ] || exit 1\ncat "$SERVE_FIXTURE"\n')
        tailscale.chmod(0o700)
        serve_config = temp / "serve.json"
        tailscale_env = dict(counted, SERVE_FIXTURE=str(serve_config))
        serve_route = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8123"}}}
        config = {"TCP": {"8443": {"HTTPS": True}}, "Web": {"pitwall.example.test:8443": serve_route}}
        serve_config.write_text(json.dumps(config))
        command = [str(CLI), "mobile", "--check", "--json", "--port", "8123", "--control",
                   "--tailscale-user", LOGIN, "--origin", "https://pitwall.example.test:8443"]
        private = subprocess.run(command, env=tailscale_env, capture_output=True, check=True, timeout=5)
        assert json.loads(private.stdout)["transport"] == "private-serve" and LOGIN.encode() not in private.stdout
        mismatch = subprocess.run(command + ["--port", "8124"], env=tailscale_env, capture_output=True, timeout=5)
        assert mismatch.returncode == 1 and b"No matching HTTPS Serve route" in mismatch.stderr
        config["Web"]["public.example.test:8443"] = serve_route
        config["AllowFunnel"] = {"public.example.test:8443": True}
        serve_config.write_text(json.dumps(config))
        public = subprocess.run(command, env=tailscale_env, capture_output=True, timeout=5)
        assert public.returncode == 1 and not public.stdout and b"Funnel exposes" in public.stderr

        moved = tmux("new-window", "-dP", "-t", "=personal:", "-n", "moving", "-F", "#{pane_id}",
                     "-c", str(allowed), "printf 'Scoped preview sample\n'; exec sleep 300")
        tmux("set", "-p", "-t", moved, "@pitwall_state", "working")
        with preview(env, allowed, "--terminal") as port:
            data = json.loads(get(port, "/api/snapshot")[1])
            moving = next(lane["terminal"] for lane in data["lanes"] if lane["name"] == "moving")
            query = "?lane=" + quote(moving, safe="")
            with event_stream(port, "/api/terminal" + query, {}) as stream:
                assert "Scoped preview sample" in event_data(stream)["output"]
                tmux("move-window", "-d", "-s", "personal:moving", "-t", "=personal-other:")
                assert event_data(stream) is None, "cached preview leaked a lane moved out of scope"
            assert get(port, "/api/terminal/preview" + query)[0] == 404
        tmux("kill-pane", "-t", moved)

        with preview(env, allowed, "--include-usage", "--tailscale-user", LOGIN) as port:
            authorized = [("Tailscale-User-Login", LOGIN)]
            assert get(port, "/")[0] == 403
            assert get(port, "/api/snapshot", [("Tailscale-User-Login", "other@example.test")])[0] == 403
            assert get(port, "/api/snapshot", authorized * 2)[0] == 403
            assert get(port, "/", authorized)[0] == 200
            module_status, module = get(port, "/components.js", authorized)
            assert module_status == 200 and b"export function laneRow" in module
            module_status, module = get(port, "/terminal-history.js", authorized)
            assert module_status == 200 and b"export function openHistorySearch" in module
            font_status, font = get(port, "/fonts/geist-latin.woff2", authorized)
            assert font_status == 200 and font.startswith(b"wOF2")
            assert get(port, "/api/snapshot", authorized, method="POST")[0] == 404
            assert get(port, "/api/control", authorized)[0] == 404
            assert get(port, "/manifest.webmanifest", authorized)[0] == 200
            assert get(port, path, authorized)[0] == 404
            status, body = get(port, "/api/snapshot", authorized)
            data = json.loads(body)
            assert status == 200 and data["workspace"] == "personal" and data["lanes"] == expected, body
            assert data["usage"] == [{"provider": "Codex", "window": "5h", "percent": 32, "reset": 0}], body
            tmux("kill-session", "-t", "=personal")
            assert get(port, "/api/snapshot", authorized)[0] == 503
    finally:
        tmux("kill-server", check=False)

print("ok   mobile preview, scoped terminal control, access, push endpoints and offline status")
