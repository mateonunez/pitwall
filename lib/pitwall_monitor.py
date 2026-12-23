"""Reconcile tracked Claude watches with terminal task notifications."""

import json
import re
import sys
from pathlib import Path


TASK_ID = r"[A-Za-z0-9._-]+"
IDENTITY = re.compile(r"[A-Za-z0-9:_.-]+\Z")
TERMINAL = re.compile(r"<status>\s*(?:completed|failed|stopped|killed|cancelled|canceled|timed_out)\s*</status>")
HEADER = re.compile(rf"\s*<task-notification>\s*<task-id>\s*({TASK_ID})\s*</task-id>")


def finished(path, session, ids):
    ended = set()
    try:
        log = Path(path)
        if not log.is_file():
            return ended
        with log.open("rb") as stream:
            # shortcut: bound reads to the transcript tail until Claude exposes a completion hook.
            offset = max(0, stream.seek(0, 2) - 2 * 1024 * 1024)
            stream.seek(offset)
            if offset:
                stream.readline()
            for line in stream:
                if b"<task-notification>" not in line:
                    continue
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(record, dict) or (
                    record.get("type"), record.get("operation"), record.get("sessionId")
                ) != ("queue-operation", "enqueue", session):
                    continue
                content = record.get("content")
                if not isinstance(content, str):
                    continue
                header = content.partition("<summary>")[0]
                task = HEADER.match(header)
                if task and task[1] in ids and TERMINAL.search(header):
                    ended.add(task[1])
    except OSError:
        pass
    return ended


def main():
    seen = set()
    for line in sys.stdin:
        row = line.rstrip("\n").split("\t", 6)
        if len(row) != 7:
            continue
        pane, session, total, shell, tracked, source, path = row
        if pane in seen or not re.fullmatch(r"%\d+", pane) or not IDENTITY.fullmatch(session):
            continue
        tasks = [token for token in tracked.split("+") if re.fullmatch(rf"[ms]\.{TASK_ID}", token)]
        if not tasks or "+".join(tasks) != tracked or not total.isdigit() or not shell.isdigit():
            continue
        producer = session
        if source != "-":
            producer, _, encoded = source.partition("/")
            if not IDENTITY.fullmatch(producer) or not re.fullmatch(r"(?:[a-f0-9]{2})+", encoded):
                continue
            try:
                path = bytes.fromhex(encoded).decode()
            except ValueError:
                continue
            if "\x00" in path:
                continue
        seen.add(pane)
        ended = finished(path, producer, {token[2:] for token in tasks})
        if not ended:
            continue
        remaining = "+".join(token for token in tasks if token[2:] not in ended) or "-"
        shell_left = max(0, int(shell) - sum(token[0] == "s" and token[2:] in ended for token in tasks))
        native_left = max(0, int(total) - int(shell) - sum(token[0] == "m" and token[2:] in ended for token in tasks))
        print(pane, session, total, shell, tracked, source, shell_left + native_left, shell_left, remaining)


if __name__ == "__main__":
    main()
