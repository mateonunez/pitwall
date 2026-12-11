import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = runpy.run_path(str(ROOT / "lib/pitwall_desktop.py"))
INVENTORY = runpy.run_path(str(ROOT / "lib/pitwall_sessions.py"))["inventory"]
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
    def test_inventory_uses_the_tmux_display_states_used_by_web(self):
        pane = {"server": "123:456", "window": "Project",
                "harness": "codex", "agent_session": ""}
        fixture = ROOT / "test/fixtures/session-state.json"
        cases = json.loads(fixture.read_text(encoding="utf-8"))
        rows = [dict(pane, id=f"%{index}", **case["lane"]) for index, case in enumerate(cases, 1)]
        with patch("sys.platform", "linux"), patch.dict(INVENTORY.__globals__, read_lanes=lambda *_: rows):
            result = INVENTORY({})
        self.assertEqual([row["state"] for row in result["sessions"]],
                         [case["displayState"] for case in cases])

    def test_sources_share_the_contract_without_overwriting_each_other(self):
        pane = {"server": "123:456", "id": "%2", "window": "Project",
                "harness": "codex", "agent_session": THREAD, "state": "asking"}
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
             "conversation": THREAD, "state": "asking"},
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
                "harness": "codex", "agent_session": "", "state": "working"}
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


if __name__ == "__main__":
    unittest.main()
