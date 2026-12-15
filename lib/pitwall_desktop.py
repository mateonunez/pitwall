"""Discover local conversations still owned by ChatGPT Desktop."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


THREAD_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DESKTOP_SERVER = re.compile(
    r"^/.*/ChatGPT\.app/Contents/Resources/codex-cli/CodexCLI\.app/Contents/MacOS/codex "
    r"(?:.* )?app-server(?: |$)"
)


def desktop_threads(home):
    ps = subprocess.run(
        ["/bin/ps", "-Aww", "-o", "uid=,pid=,command="],
        capture_output=True, text=True, errors="replace", timeout=3, check=True,
    )
    pids = []
    for line in ps.stdout.splitlines():
        fields = line.split(maxsplit=2)
        if len(fields) == 3 and fields[0] == str(os.getuid()) and DESKTOP_SERVER.match(fields[2]):
            pids.append(fields[1])
    locks = home / "thread-writer-locks"
    if not pids or not locks.is_dir():
        return []
    # shortcut: writer-lock layout is private, replace when Desktop exposes a local observer API.
    files = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-a", "-p", ",".join(pids), "+d", str(locks), "-Fn"],
        capture_output=True, text=True, errors="replace", timeout=3,
    )
    if files.returncode and (files.returncode != 1 or files.stderr):
        raise OSError("Could not inspect Desktop's open files")
    threads = set()
    for line in files.stdout.splitlines():
        if line.startswith("n"):
            path = Path(line[1:])
            if path.parent == locks and path.suffix == ".lock" and THREAD_ID.fullmatch(path.stem):
                threads.add(path.stem)
    if not threads:
        return []
    titles = {}
    try:
        with (home / "session_index.jsonl").open(encoding="utf-8", errors="replace") as index:
            for line in index:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                thread_id = entry.get("id")
                title = entry.get("thread_name")
                if isinstance(thread_id, str) and thread_id in threads and isinstance(title, str):
                    titles[thread_id] = "".join(c for c in title[:160] if c.isprintable()).strip()
    except OSError:
        pass
    return [
        {"id": thread_id, "title": titles.get(thread_id) or None,
         "url": f"codex://threads/{thread_id}"}
        for thread_id in sorted(threads)
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pitwall desktop")
    parser.add_argument("--json", action="store_true", help="print a JSON list")
    commands = parser.add_subparsers(dest="command")
    opener = commands.add_parser("open", help="open a conversation owned by Desktop")
    opener.add_argument("id")
    args = parser.parse_args(argv)
    if args.command == "open" and (args.json or not THREAD_ID.fullmatch(args.id)):
        parser.error("open requires one full thread ID")
    if sys.platform != "darwin":
        print("pitwall: Desktop discovery is available on macOS.", file=sys.stderr)
        return 1
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
        threads = desktop_threads(home)
        if args.command == "open":
            thread = next((thread for thread in threads if thread["id"] == args.id), None)
            if thread is None:
                print("pitwall: Desktop no longer owns that conversation.", file=sys.stderr)
                return 1
            subprocess.run(
                ["/usr/bin/open", thread["url"]],
                capture_output=True, timeout=3, check=True,
            )
        elif args.json:
            print(json.dumps(threads))
        elif threads:
            print("Local Codex conversations held by ChatGPT Desktop")
            for thread in threads:
                title = thread["title"] or "Untitled"
                print(f"{thread['id']}  {title}")
        else:
            print("No local Codex conversations found in ChatGPT Desktop.")
    except (OSError, subprocess.SubprocessError, RuntimeError):
        print("pitwall: could not inspect or open ChatGPT Desktop conversations.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
