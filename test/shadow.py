"""Feed synthetic observations to an isolated tmux hook and a read-only Rust replay."""

import json
import os
import select
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
REPLAY = Path(sys.argv[1]).resolve()
FIRST = "018d0000-0001-7000-8000-000000000000"
NEXT = "018d0000-0002-7000-8000-000000000000"
WORKER = "01234567-aaaa-bbbb-cccc-000000000001"


def parked_worker(work, tmux, pane):
    pid, window = tmux("display", "-pt", pane, "#{pane_pid} #{window_id}").split()
    root = work / ".claude"
    job = WORKER.split("-")[0]
    state = root / "jobs" / job / "state.json"
    state.parent.mkdir(parents=True)
    state.write_text("{}")
    sessions = root / "sessions"
    sessions.mkdir()
    owner = dict(pid=int(pid), kind="interactive", sessionId="fixture", status="idle",
                 parkedJobId=job, tmux=f"studio:{window}.{pane}")
    worker = dict(pid=os.getpid(), kind="bg", sessionId=WORKER, status="busy", jobId=job)
    for row in (owner, worker):
        (sessions / f"{row['pid']}.json").write_text(json.dumps(row))


def check_replacement(tmux, env, pane, old_request):
    assert tmux("display", "-pt", pane, "#{@pitwall_question}|#{@pitwall_choices}|#{@pitwall_urgent}") == "||"
    # Test the real answer predicate with the new timestamp even if the second rolled over.
    # A marker stands in for send-keys. The stale version must fail and the live one must work.
    subprocess.run(["sh", "-ec", """
        . "$1/lib/pitwall-actions.sh"
        binding=$(tmux display -pt "$2" "$LANE_ACTION_TARGET")
        since=$(tmux display -pt "$2" "$LANE_ACTION_SINCE")
        current=$(tmux display -pt "$2" "$LANE_ACTION_VERSION")
        if lane_action_apply "$binding" "$2" "set -pt $2 @accepted stale" asking "$since" "$3"; then
            exit 1
        fi
        lane_action_apply "$binding" "$2" "set -pt $2 @accepted current" asking "$since" "$current"
    """, "sh", ROOT, pane, old_request], env=env, check=True, timeout=5)
    assert tmux("display", "-pt", pane, "#{@accepted}") == "current"


def step(event, expected, turn="", session="fixture"):
    return dict(event=event, session=session, turn=turn), expected


def snapshot(expected, delegates=(), monitors=(), waits=0, child=None):
    item, state = step("SubagentStop" if child is not None else "Stop", expected)
    item.update(tasks=dict(delegates=delegates, monitors=monitors, waits=waits), child=child)
    return item, state


def hook_payload(item):
    payload = dict(session_id=item["session"], turn_id=item["turn"])
    if item["event"] == "Notification":
        payload["notification_type"] = "idle_prompt"
    if item.get("child"):
        payload["agent_id"] = item["child"]
    if tasks := item.get("tasks"):
        payload["background_tasks"] = [
            *[dict(type="subagent", status="running", **({"id": d} if d else {})) for d in tasks["delegates"]],
            *[dict(type="monitor", status="running", id=m) for m in tasks["monitors"]],
            *[dict(type="shell", status="running", command="gh run watch 123", id=f"s{i}")
              for i in range(tasks["waits"])],
        ]
    return payload


def traces():
    bind = step("SessionStart", "idle")
    prompt = step("UserPromptSubmit", "working")
    ask = step("PermissionRequest", "asking")
    tool = step("PostToolUse", "working")
    stop = step("Stop", "done")
    shared = [bind]
    for line in (ROOT / "test/fixtures/codex-turns.txt").read_text().splitlines():
        event, turn, state = line.split()
        shared.append(step(event, state, turn))
    yield "codex", "turn-order", shared
    yield "codex", "same-turn", [
        bind, step("UserPromptSubmit", "working", FIRST), step("PermissionRequest", "asking", FIRST),
        step("PermissionRequest", "asking", FIRST), ask, step("Stop", "done", FIRST),
    ]
    yield "codex", "replace-question", [
        bind, step("UserPromptSubmit", "working", FIRST), step("PermissionRequest", "asking", FIRST),
        step("PermissionRequest", "asking", NEXT), step("Stop", "asking", FIRST),
        step("PostToolUse", "working", NEXT), step("Stop", "done", NEXT),
    ]
    yield "codex", "ambiguous", [
        bind, step("UserPromptSubmit", "working", FIRST), step("PermissionRequest", "asking", FIRST),
        step("Stop", "asking", FIRST[:-1] + "1"), step("Stop", "asking", NEXT, "foreign"),
        step("Interrupt", "idle", FIRST), step("PreToolUse", "idle", FIRST),
    ]
    yield "claude", "failure", [
        bind, prompt, ask, step("StopFailure", "asking"), tool, step("StopFailure", "done"),
        stop, step("Read", "idle"), step("Stop", "idle"), step("PreToolUse", "working"), stop,
    ]
    yield "claude", "delegated", [
        bind, prompt, snapshot("working", ["a", "b"]), step("Notification", "working"),
        step("Stop", "working"), snapshot("working", ["b"], child="a"),
        snapshot("done", ["a", "b"], ["watch"], child="b"),
        snapshot("done", child="a"), step("Read", "idle"), snapshot("idle"),
    ]
    yield "claude", "overlapping-turns", [
        bind, prompt, snapshot("working", ["old"]), prompt, snapshot("working", ["new"], ["watch"]),
        snapshot("working", child="old"), snapshot("done", child="new"),
    ]
    yield "claude", "early-child", [
        bind, prompt, snapshot("working", child="early"), snapshot("done", ["early"]),
        prompt, snapshot("working", ["early"]), snapshot("done", child="early"),
    ]
    yield "claude", "partial-identity", [
        bind, prompt, snapshot("working", ["live", ""], ["watch"]),
        snapshot("working", child="old"), snapshot("working", child=""),
        snapshot("working", child="live"), snapshot("working", ["remaining"]),
        snapshot("done", child="remaining"),
    ]
    yield "claude", "unnamed-child", [
        bind, prompt, snapshot("working", [""]), snapshot("working", child="stale"),
        snapshot("working", ["named"], child="first"), snapshot("done", child="named"),
        prompt, snapshot("working", [""]), snapshot("working", child="old"),
        snapshot("working", ["old"]), snapshot("done", child="old"),
    ]
    yield "claude", "watch-deadline", [
        bind, prompt, snapshot("done", monitors=["watch"], waits=1), step("Expire", "done"),
        snapshot("done", monitors=["watch"], waits=1), step("Read", "idle"),
        snapshot("idle", monitors=["next"]), prompt, ask, step("Notification", "asking"),
        tool, snapshot("done"),
    ]
    yield "claude", "parked-worker", [bind, prompt, ask, tool, stop, prompt, stop]
    yield "hermes", "gateway", [bind, prompt, ask, tool, stop]
    for agent in ("codex", "claude", "hermes"):
        yield agent, "unordered-questions", [bind, prompt, ask, ask, tool, stop]
        yield agent, "read-replay", [
            bind, prompt, stop, step("Read", "idle"), step("Stop", "idle"), prompt, stop,
        ]
        yield agent, "late-start", [
            bind, prompt, step("SessionStart", "working"), ask, step("SessionStart", "asking"),
            tool, stop, step("SessionStart", "done"),
        ]
        yield agent, "tool-first", [bind, step("PreToolUse", "working"), ask, tool, stop]


def normalize(rows):
    # Compare identity changes, independent of each backend's clock and PID.
    for field in ("request", "result"):
        ids = {}
        for row in rows:
            key = row[field]
            row[field] = ids.setdefault(key, len(ids) + 1) if key else None


def check_native_writer(tmux, env, socket):
    writer = REPLAY.with_name("tmux")
    pane = tmux("new-window", "-dP", "-F", "#{pane_id}", "exec sleep 120")
    tmux("set", "-pt", pane, "@pitwall_state", "idle", ";", "set", "-pt", pane, "@pitwall_since", "1",
         ";", "set", "-pt", pane, "@pitwall_session", "fixture", ";", "set", "-pt", pane, "@pitwall_harness", "codex")
    command = [writer, socket, pane]
    first = f"UserPromptSubmit {FIRST}\n"
    for version in ("", "v2"):
        tmux("set", "-pt", pane, "@pitwall_fixture", version)
        refused = subprocess.run(command, input=first, env=env, text=True, capture_output=True, timeout=5)
        assert refused.returncode and "incompatible fixture" in refused.stderr
    tmux("set", "-pt", pane, "@pitwall_fixture", "v1")
    turns = (ROOT / "test/fixtures/codex-turns.txt").read_text().splitlines()
    with subprocess.Popen(command, env=env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        for line in turns:
            event, turn, expected = line.split()
            proc.stdin.write(f"{event} {turn}\n")
            proc.stdin.flush()
            if not select.select([proc.stdout], [], [], 5)[0]:
                proc.kill()
                raise AssertionError("Native writer timed out")
            observed = proc.stdout.readline().strip()
            if not observed:
                raise AssertionError(proc.stderr.read())
            actual = tmux("display", "-pt", pane, "#{@pitwall_state}|#{@pitwall_request}")
            state, request = actual.split("|")
            assert state == observed == expected and bool(request) == (state == "asking"), (line, actual)
        # Another event changes the pane while the Rust owner holds an older receipt.
        tmux("set", "-pt", pane, "@pitwall_request", "99.1")
        _, error = proc.communicate("UserPromptSubmit 018d0000-0004-7000-8000-000000000000\n", timeout=5)
        assert proc.returncode and "stale or uncertain" in error, error
    assert tmux("display", "-pt", pane, "#{@pitwall_state}|#{@pitwall_request}") == "done|99.1"
    # Switch writers only for a new event. The previous closed turn stays closed.
    for event, turn, expected in [("PreToolUse", turns[-1].split()[1], "done"),
                                  ("UserPromptSubmit", "018d0000-0005-7000-8000-000000000000", "working")]:
        subprocess.run([ROOT / "bin/pitwall-hook", event, "codex"], env=dict(env, TMUX_PANE=pane),
                       text=True, input=json.dumps(dict(session_id="fixture", turn_id=turn)), check=True, timeout=5)
        assert tmux("display", "-pt", pane, "#{@pitwall_state}") == expected
    # A replacement process in the same pane must invalidate a writer even
    # when all session fields and state timestamps are identical.
    tmux("set", "-pt", pane, "@pitwall_state", "idle", ";", "set", "-pt", pane, "@pitwall_since", "1")
    for option in ("turn", "request", "review_generation"):
        tmux("set", "-put", pane, "@pitwall_" + option)
    with subprocess.Popen(command, env=env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        proc.stdin.write(first)
        proc.stdin.flush()
        if not select.select([proc.stdout], [], [], 5)[0]:
            proc.kill()
            raise AssertionError("Native writer timed out")
        assert proc.stdout.readline().strip() == "working"
        tmux("respawn-pane", "-kt", pane, "exec sleep 120")
        _, error = proc.communicate(f"PermissionRequest {FIRST}\n", timeout=5)
        assert proc.returncode and "stale or uncertain" in error, error
    assert tmux("display", "-pt", pane, "#{@pitwall_state}") == "working"
    tmux("kill-window", "-t", pane)
    print("Private Rust writer, stale receipt rejection and POSIX handoff passed.")


def check_clients(tmux, env):
    sys.path.insert(0, str(ROOT / "lib"))
    from pitwall_mobile import snapshot
    from pitwall_sessions import inventory

    rows = json.loads((ROOT / "test/fixtures/lane-states.json").read_text())
    for row in rows:
        pane = tmux("new-window", "-dP", "-F", "#{pane_id}", "-n", row["window"], "exec sleep 120")
        tmux("set", "-pt", pane, "@pitwall_state", row["state"],
             ";", "set", "-pt", pane, "@pitwall_harness", row["harness"],
             ";", "set", "-pt", pane, "@pitwall_monitors", str(int(row["monitoring"])),
             ";", "set", "-pt", pane, "@pitwall_failed", str(int(row["display_state"] == "failed")))
    tmux("new-session", "-ds", "linked", "exec sleep 120")
    tmux("link-window", "-ds", "shadow:watch", "-t", "linked:")
    expected = {r["window"]: (r["display_state"], r["unread"], r["monitoring"]) for r in rows}
    args = SimpleNamespace(control=False, terminal=False, include_usage=False, workspace="", root=[], exact_root=[])
    sessions = inventory(env)["sessions"]
    for lanes in ([s for s in sessions if s["source"] == "tmux"], snapshot(args, env)["lanes"]):
        assert len(lanes) == len(expected), lanes
        actual = {r["name"]: (r["state"], r["unread"], r["monitoring"]) for r in lanes}
        assert actual == expected, actual
    board = tmux("new-session", "-dP", "-F", "#{pane_id}", "-s", "board", "-x", "160", "-y", "40",
                 f"env TERM=xterm-256color bash '{ROOT}/bin/pitwall-dash'")
    for _ in range(60):
        screen = tmux("capture-pane", "-pt", board)
        if "◆ 2" in screen and "✓ 3" in screen and any(f"{spin} 2" in screen for spin in "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"):
            break
        time.sleep(0.1)
    else:
        raise AssertionError(screen)
    tmux("send-keys", "-t", board, "C-c")
    for _ in range(60):
        if "board" not in tmux("list-sessions", "-F", "#{session_name}").splitlines():
            break
        time.sleep(0.05)
    else:
        raise AssertionError("Dashboard did not exit")
    tmux("kill-session", "-t", "linked")
    for row in rows:
        tmux("kill-window", "-t", "shadow:" + row["window"])
    print("CLI, web snapshot and dashboard matched the shared lane fixture.")


def compare(directory):
    work = Path(directory).resolve()
    socket = work / "tmux"
    env = dict(PATH=os.environ["PATH"], HOME=str(work), LANG=os.environ.get("LANG") or "en_US.UTF-8", TMUX=f"{socket},0,0",
               XDG_CONFIG_HOME=str(work / "config"), XDG_STATE_HOME=str(work / "state"),
               XDG_DATA_HOME=str(work / "data"), PITWALL_FEATURE_USAGE="off")

    def tmux(*args):
        return subprocess.check_output(["tmux", "-S", str(socket), *args], env=env, text=True, timeout=5).rstrip("\n")

    # Count tmux calls in the foreground hook only. The server and its background
    # callbacks inherit the original PATH.
    wrapper = work / "tmux-bin"
    wrapper.mkdir()
    counter = wrapper / "tmux"
    counter.write_text('#!/bin/sh\necho "$*" >> "$HOME/calls"\nexec "$REAL_TMUX" "$@"\n')
    counter.chmod(0o700)
    tmux("-f", "/dev/null", "new-session", "-ds", "shadow", "-c", str(work), "exec sleep 120")
    errors = []
    count = 0
    try:
        tmux("set", "-g", "@pitwall-urgent-after", "0", ";", "set", "-g", "@pitwall_quota_at", "4102444800",
             ";", "set", "-g", "@pitwall-state-fmt", "#{@pitwall_state}")
        check_clients(tmux, env)
        check_native_writer(tmux, env, Path(directory) / "tmux")
        for agent, name, steps in traces():
            pane = tmux("new-window", "-dP", "-F", "#{pane_id}", "-c", str(work), "exec sleep 120")
            if agent == "codex":
                tmux("set", "-p", "-t", pane, "@pitwall_session", "fixture")
            if name == "parked-worker":
                parked_worker(work, tmux, pane)
            record = work / "state/pitwall/lanes/fixture"
            inputs = [event for event, _ in steps]
            output = subprocess.check_output([REPLAY], input=json.dumps(inputs), text=True, timeout=5, env={})
            rust = [json.loads(line) for line in output.splitlines()]
            assert len(rust) == len(inputs)
            observed = []
            for index, item in enumerate(inputs):
                payload = hook_payload(item)
                hook_env = dict(env, TMUX_PANE=pane)
                if index and name in ("parked-worker", "gateway"):
                    hook_env["TMUX_PANE"] = ""
                    if name == "parked-worker":
                        payload["session_id"] = WORKER
                replacement = (item["event"] == "PermissionRequest" and observed and observed[-1]["request"]
                               and (name != "same-turn" or item["turn"]))
                calls = work / "calls"
                counted = dict(hook_env, PATH=f"{wrapper}:{env['PATH']}", REAL_TMUX=shutil.which("tmux"))
                if replacement:
                    calls.write_text("")
                    hook_env = counted
                    tmux("set", "-pt", pane, "@pitwall_urgent", "1", ";", "set", "-pt", pane, "@pitwall_question", "old",
                         ";", "set", "-pt", pane, "@pitwall_choices", "old")
                if item["event"] == "Expire":
                    # Move only the test pane's deadline into the past.
                    tmux("set", "-pt", pane, "@pitwall_monitor_until", "1")
                    subprocess.run([ROOT / "bin/pitwall", "_expire-monitor", pane, item["session"], "1"],
                                   env=env, check=True, timeout=5)
                elif item["event"] == "Read":
                    window = tmux("display", "-pt", pane, "#{window_id}")
                    subprocess.run([ROOT / "bin/pitwall", "seen", window], env=env, check=True, timeout=5)
                else:
                    subprocess.run([ROOT / "bin/pitwall-hook", item["event"], agent], env=hook_env,
                                   text=True, input=json.dumps(payload), check=True, timeout=5)
                if replacement:
                    check_replacement(tmux, env, pane, observed[-1]["request"])
                    commands = calls.read_text()
                    assert "_question " in commands
                    assert "_escalate " not in commands, "Urgency disabled but escalation scheduled"
                if name == "parked-worker":
                    if not index:
                        original = record.read_bytes()
                        assert original.startswith(b"claude\tfixture\t")
                    assert record.read_bytes() == original
                    assert not record.with_name(WORKER).exists()
                if name == "tool-first" and item["event"] == "PreToolUse":
                    calls.write_text("")
                    subprocess.run([ROOT / "bin/pitwall-hook", "PreToolUse", agent], env=counted,
                                   text=True, input=json.dumps(payload), check=True, timeout=5)
                    assert 0 < len(calls.read_text().splitlines()) <= 2, calls.read_text()
                fields = tmux("display", "-p", "-t", pane,
                              "#{@pitwall_state}|#{@pitwall_session}|#{@pitwall_request}|#{@pitwall_review_generation}|"
                              "#{@pitwall_result_outcome}|#{@pitwall_failed}|#{@pitwall_delegated}|#{@pitwall_monitors}")
                state, session, request, result, outcome, failed, delegates, monitors = fields.split("|")
                observed.append(dict(state=state, session=session, unread=state == "done",
                                     delegates=int(delegates or 0), monitors=int(monitors or 0),
                                     result_failed=outcome == "failed", unread_failure=state == "done" and failed == "1",
                                     request=request if state == "asking" else None, result=result))
            tmux("kill-window", "-t", pane)
            normalize(observed)
            normalize(rust)
            for i, ((item, expected), actual, model) in enumerate(zip(steps, observed, rust), 1):
                count += 1
                if actual != model or actual["state"] != expected:
                    errors.append(f"{agent}/{name} #{i} {item['event']} expected {expected}: tmux={actual} core={model}")
    finally:
        tmux("kill-server")
    if errors:
        raise AssertionError("\n".join(errors))
    print(f"Shadow replay matched {count} observations across Codex, Claude and Hermes.")


with tempfile.TemporaryDirectory(prefix="pw-shadow-", dir="/tmp") as directory:
    compare(directory)
