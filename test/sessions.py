import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = runpy.run_path(str(ROOT / "lib/pitwall_desktop.py"))
INVENTORY = runpy.run_path(str(ROOT / "lib/pitwall_sessions.py"))["inventory"]
MOBILE = runpy.run_path(str(ROOT / "lib/pitwall_mobile.py"))
THREAD = "00000000-0000-7000-8000-000000000001"
STALE = "00000000-0000-7000-8000-000000000002"
APP = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"


class Desktop(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.locks = self.home / "thread-writer-locks"
        self.locks.mkdir()
        self.ps = subprocess.CompletedProcess("ps", 0, stdout=(
            f"{os.getuid()} 12 {APP} -c features.code_mode_host=true app-server\n"
            f"{os.getuid()} 13 {APP} exec-server\n"
            f"{os.getuid()} 14 /usr/local/bin/codex app-server --listen unix://\n"
            f"{os.getuid() + 1} 15 {APP} app-server\n"
        ))
        self.files = subprocess.CompletedProcess("lsof", 0, stdout=(
            f"p12\nn{self.locks / (THREAD + '.lock')}\nn{self.locks / (THREAD + '.lock')}\n"
            f"n{self.locks / 'not-a-thread.lock'}\nn/tmp/{STALE}.lock\n"
        ))
        patch.dict(os.environ, {"CODEX_HOME": str(self.home)}).start()
        patch("sys.platform", "darwin").start()

    def test_only_desktop_owned_threads_and_safe_titles(self):
        (self.locks / f"{STALE}.lock").touch()
        (self.home / "session_index.jsonl").write_text(
            'malformed\n[]\n'
            f'{{"id":"{THREAD}","thread_name":"Old title"}}\n'
            f'{{"id":"{THREAD}","thread_name":"Desktop\\u001b"}}\n'
            f'{{"id":"{STALE}","thread_name":"Previously open"}}\n',
            encoding="utf-8",
        )
        with patch("subprocess.run", side_effect=[self.ps, self.files]) as run:
            self.assertEqual(DESKTOP["desktop_threads"](self.home), [
                {"id": THREAD, "title": "Desktop", "url": f"codex://threads/{THREAD}"},
            ])
        self.assertIn("12", run.call_args.args[0])
        for excluded in ("13", "14", "15"):
            self.assertNotIn(excluded, run.call_args.args[0])

    def test_missing_app_and_no_open_files(self):
        empty = subprocess.CompletedProcess("ps", 0, stdout="")
        with patch("subprocess.run", return_value=empty) as run:
            self.assertEqual(DESKTOP["desktop_threads"](self.home), [])
            run.assert_called_once()
        empty = subprocess.CompletedProcess("lsof", 1, stdout="", stderr="")
        with patch("subprocess.run", side_effect=[self.ps, empty]):
            self.assertEqual(DESKTOP["desktop_threads"](self.home), [])

    def test_exact_thread_and_recheck_before_opening(self):
        with patch("subprocess.run", side_effect=[self.ps, self.files]) as run:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(DESKTOP["main"](["open", STALE]), 1)
            self.assertEqual(run.call_count, 2)
        with patch("subprocess.run", side_effect=[self.ps, self.files, None]) as run:
            self.assertEqual(DESKTOP["main"](["open", THREAD]), 0)
            self.assertEqual(run.call_args.args[0], ["/usr/bin/open", f"codex://threads/{THREAD}"])

    def test_probe_failure_is_not_an_empty_snapshot(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ps", 3)):
            with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(DESKTOP["main"](["--json"]), 1)
            self.assertEqual(output.getvalue(), "")


class Inventory(unittest.TestCase):
    def test_partial_tmux_read_does_not_publish_incomplete_inventory(self):
        partial = dict(id="%0", server="1:2", state="working", harness="codex")
        with patch("sys.platform", "linux"), patch.dict(
            INVENTORY.__globals__, read_lanes=lambda *_: [partial],
        ):
            result = INVENTORY({})
        self.assertEqual(result["sources"]["tmux"], "unavailable")
        self.assertEqual(result["sessions"], [])

    def test_replacement_outside_scope_cannot_hide_a_visible_lane(self):
        with tempfile.TemporaryDirectory() as directory:
            approved = str(Path(directory).resolve())
            scope = SimpleNamespace(root=[], exact_root=[approved], workspace="")
            old = dict(id="old", agent_session=THREAD, pane_pid=False, folder=approved, session="test")
            new = dict(old, id="new", previous="old", resume=THREAD, folder=str(Path(approved).parent))
            pty = Mock()
            pty.lanes.return_value = [old, new]
            with patch.dict(INVENTORY.__globals__, read_lanes=Mock(side_effect=OSError)):
                sources, rows = INVENTORY.__globals__["terminal_inventory"]({}, scope=scope, pty=pty)
            self.assertEqual(sources, {"tmux": "unavailable", "local-pty": "available"})
            self.assertEqual(rows, [old])

    def test_local_inventory_isolates_bad_records_and_hides_replaced_lanes(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as directory, patch("sys.platform", "linux"), patch.dict(
            INVENTORY.__globals__, read_lanes=lambda *_: [],
        ):
            root = Path(directory)

            def ended(name, previous=None):
                path = root / (name * 32)
                path.mkdir()
                record = dict(created=1, window=name, session="demo", origin=None, folder=directory,
                              previous=previous, resume=THREAD if previous else "")
                (path / "lane.json").write_text(json.dumps(record))
                (path / "status.json").write_text(json.dumps(dict(exited=True, session=THREAD)))
                return "pty-" + path.name

            original = ended("a")
            current = ended("b", original)
            status = root / ("a" * 32) / "status.json"
            status.write_text(json.dumps(dict(exited=True, session=STALE)))
            rows = INVENTORY({}, pty_state=directory)["sessions"]
            self.assertEqual({row["id"] for row in rows}, {original, current})
            status.write_text(json.dumps(dict(exited=True, session=THREAD)))
            broken = root / ("c" * 32)
            broken.mkdir()
            for invalid in ({"created": 1}, {"created": None}, {"session": [], "window": 2, "created": 1}):
                with self.subTest(invalid=invalid):
                    (broken / "lane.json").write_text(json.dumps(invalid))
                    result = INVENTORY({}, pty_state=directory)
                    self.assertEqual(result["sources"]["local-pty"], "available")
                    self.assertEqual([row["id"] for row in result["sessions"]], [current])
                    with self.assertRaises(ValueError):
                        INVENTORY.__globals__["PtyLanes"](directory).lanes(strict=True)

    def test_local_launch_fails_before_dispatch_without_replacing_the_saved_lane(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            root = Path(directory).resolve()
            pty = INVENTORY.__globals__["PtyLanes"](directory, root / "missing-host")
            source = root / ("a" * 32)
            source.mkdir()
            metadata = dict(created=1, window="old", session="demo", folder=str(root))
            (source / "lane.json").write_text(json.dumps(metadata))
            (source / "status.json").write_text(json.dumps(dict(exited=True, session=THREAD)))
            previous = pty.row("pty-" + source.name)
            partial = root / ("c" * 32)
            partial.mkdir()
            (partial / "lane.json").write_text("{")
            self.assertEqual(pty.lanes(strict=True), [previous])
            (partial / "tty").touch()
            with self.assertRaises(ValueError):
                pty.lanes(strict=True)
            (partial / "tty").unlink()
            args = (dict(name="old", workspace="demo"), str(root), "/bin/false", STALE, {})
            with self.assertRaises(FileNotFoundError):
                pty.start(*args, previous=previous)
            self.assertEqual(pty.lanes(strict=True), [previous])
            interrupted = root / ("b" * 32)
            interrupted.mkdir()
            (interrupted / "lane.json").write_text(json.dumps(dict(metadata, previous=previous["id"], resume=THREAD)))
            visible = INVENTORY.__globals__["visible_lanes"](pty.lanes(strict=True))
            self.assertEqual(visible, [previous])
            (source / "lane.json").write_text(json.dumps(dict(metadata, session="changed")))
            with self.assertRaises(ValueError):
                pty.start(*args, previous=previous)

    def test_inventory_uses_the_tmux_display_states_used_by_web(self):
        fixture = ROOT / "test/fixtures/session-state.json"
        cases = json.loads(fixture.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            socket_path = str(Path(directory).resolve() / "tmux.sock")
            tmux = ["tmux", "-S", socket_path]
            subprocess.run(tmux + ["-f", "/dev/null", "new-session", "-ds", "contract"], check=True)
            try:
                def run(*args):
                    return subprocess.check_output(tmux + list(args), text=True).strip()

                run("set", "-g", "@pitwall-state-fmt", "#{@pitwall_state}")
                run("set", "-g", "@pitwall_automanaged", "on")
                for index, case in enumerate(cases, 1):
                    pane = run("new-window", "-dP", "-t", "contract", "-n", f"lane-{index}", "-F", "#{pane_id}")
                    lane = case["lane"]
                    run("set", "-p", "-t", pane, "@pitwall_state", lane["state"])
                    run("set", "-p", "-t", pane, "@pitwall_harness", "codex")
                    for field, option in (("monitoring", "monitors"), ("failed", "failed")):
                        if lane.get(field):
                            run("set", "-p", "-t", pane, f"@pitwall_{option}", "1")
                    if lane.get("draft"):
                        pid = run("display", "-p", "-t", pane, "#{pane_pid}")
                        run("set", "-p", "-t", pane, "@pitwall_input_draft", f"{pid}:")

                env = dict(os.environ, TMUX=f"{socket_path},0,0", PITWALL_FEATURE_USAGE="off",
                           XDG_STATE_HOME=directory)
                with patch("sys.platform", "linux"):
                    result = INVENTORY(env)
                sessions = {row["name"]: row for row in result["sessions"]}
                for index, case in enumerate(cases, 1):
                    row = sessions[f"lane-{index}"]
                    self.assertEqual(row["state"], case["displayState"], case)
                    self.assertEqual(row["unread"], case["lane"]["state"] == "done", case)
                    self.assertEqual(row["monitoring"], case["lane"].get("monitoring", False), case)
            finally:
                subprocess.run(tmux + ["kill-server"], check=True)

    def test_sources_share_the_contract_without_overwriting_each_other(self):
        pane = {"server": "123:456", "id": "%2", "window": "Project",
                "harness": "codex", "agent_session": THREAD, "state": "asking", "display_state": "asking",
                "monitoring": False, "unread": False}
        threads = [{"id": THREAD, "title": "Project"}]
        with patch("sys.platform", "darwin"), patch.dict(
            INVENTORY.__globals__,
            read_lanes=lambda *_: [pane, pane, dict(pane, id="%3", state="gone")],
            desktop_threads=lambda _: threads,
        ):
            result = INVENTORY({})
        self.assertEqual(result["sources"], {"tmux": "available", "codex-desktop": "available"})
        self.assertEqual(result["sessions"], [
            {"source": "tmux", "id": "123:456/%2", "agent": "codex", "name": "Project",
             "conversation": THREAD, "state": "asking", "monitoring": False, "unread": False},
            {"source": "codex-desktop", "id": THREAD, "agent": "codex", "name": "Project",
             "conversation": THREAD, "state": None},
        ])

    def test_each_source_survives_the_other_being_unavailable(self):
        with patch("sys.platform", "darwin"), patch.dict(
            INVENTORY.__globals__, read_lanes=lambda *_: {},
            desktop_threads=lambda _: [{"id": THREAD, "title": None}],
        ):
            result = INVENTORY({})
        self.assertEqual(result["sources"]["tmux"], "unavailable")
        self.assertEqual(result["sessions"][0]["id"], THREAD)

        pane = {"server": "123:456", "id": "%2", "window": "Project",
                "harness": "codex", "agent_session": "", "state": "working", "display_state": "working",
                "monitoring": False, "unread": False}
        with patch("sys.platform", "darwin"), patch.dict(
            INVENTORY.__globals__, read_lanes=lambda *_: [pane],
            desktop_threads=Mock(side_effect=OSError),
        ):
            result = INVENTORY({})
        self.assertEqual(result["sources"]["codex-desktop"], "unavailable")
        self.assertEqual(result["sessions"][0]["state"], "working")

        with patch("sys.platform", "linux"), patch.dict(
            INVENTORY.__globals__, read_lanes=lambda *_: [],
        ):
            result = INVENTORY({})
        self.assertEqual(result, {"sources": {"tmux": "available", "codex-desktop": "unsupported"}, "sessions": []})


class NativeCodex(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.project = root / "approved"
        self.project.mkdir()
        self.nested = self.project / "nested"
        self.nested.mkdir()
        outside = root / "approved-other"
        outside.mkdir()
        self.escape = self.project / "alias"
        self.escape.symlink_to(outside, target_is_directory=True)
        self.sock = root / "app-server.sock"
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(str(self.sock))
        self.threads = {
            "fixture-0": dict(cwd=str(self.project), status={"type": "active", "activeFlags": ["waitingOnUserInput"]}),
            "fixture-1": dict(cwd=str(self.nested), status={"type": "idle"}),
            "fixture-2": dict(cwd=str(self.escape), status={"type": "active"}),
            "fixture-3": dict(cwd=str(self.project), status={"type": "notLoaded"}),
        }
        self.addCleanup(patch.stopall)
        patch.dict(sys.modules, {
            "websockets.exceptions": SimpleNamespace(WebSocketException=ConnectionError),
            "websockets.sync.client": SimpleNamespace(unix_connect=self.connect),
        }).start()

    def connect(self, **args):
        self.assertEqual(args["path"], str(self.sock))
        pending = []

        def send(raw):
            request = json.loads(raw)
            method = request["method"]
            if method == "initialized":
                return
            params = request["params"]
            if method == "initialize":
                result = {}
            elif method == "thread/loaded/list":
                if params.get("cursor"):
                    self.assertEqual(params["cursor"], "more")
                    result = {"data": ["fixture-0", "fixture-2", "fixture-3"]}
                else:
                    result = {"data": ["fixture-0", "fixture-1"], "nextCursor": "more"}
            else:
                self.assertEqual(method, "thread/read")
                self.assertIs(params["includeTurns"], False)
                key = params["threadId"]
                result = {"thread": {"id": key, "name": "Fixture", "preview": "private text", **self.threads[key]}}
            pending.append(json.dumps({"id": request["id"], "result": result}))

        def recv(timeout):
            self.assertGreater(timeout, 0)
            return pending.pop(0)

        return contextlib.nullcontext(SimpleNamespace(send=send, recv=recv))

    def test_scoped_web_and_cli_read_the_same_state_without_terminal_access(self):
        with patch("sys.platform", "linux"), patch.dict(INVENTORY.__globals__, read_lanes=Mock(side_effect=OSError)):
            cli = INVENTORY({}, str(self.sock))
        self.assertEqual(cli["sources"]["codex-app-server"], "available")
        self.assertEqual([row["state"] for row in cli["sessions"]], ["asking", "idle", "working"])
        self.assertNotIn("private text", json.dumps(cli))

        args = SimpleNamespace(codex_socket=str(self.sock), root=[str(self.project)], exact_root=[])
        web = MOBILE["snapshot"](args, {})
        self.assertEqual([row["state"] for row in web["lanes"]], ["asking", "idle"])
        self.assertEqual([row["conversation"] for row in web["lanes"]],
                         [MOBILE["recovery_key"]("codex", row["id"]) for row in cli["sessions"][:2]])
        self.assertFalse(web["control"])
        self.assertTrue(all("terminal" not in row and not row["unread"] for row in web["lanes"]))
        for value in ("private text", str(self.project), "fixture-0"):
            self.assertNotIn(value, json.dumps(web))
        exact = MOBILE["snapshot"](SimpleNamespace(codex_socket=str(self.sock), root=[],
                                                    exact_root=[str(self.project)]), {})
        self.assertEqual([row["state"] for row in exact["lanes"]], ["asking"])

    def test_web_requires_a_project_scope_and_rejects_terminal_controls(self):
        for flags, problem in (
            ([], "requires an absolute socket path and --root"),
            (["--root", str(self.project), "--control"], "read-only workspace"),
        ):
            result = subprocess.run([str(ROOT / "bin/pitwall"), "mobile", "--codex-socket", str(self.sock), *flags],
                                    text=True, capture_output=True, timeout=3)
            self.assertEqual(result.returncode, 2)
            self.assertIn(problem, result.stderr)


if __name__ == "__main__":
    unittest.main()
