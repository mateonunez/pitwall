"""Read live Codex conversations over an explicitly selected local socket."""

import json
import os
from pathlib import Path
import stat
import time


def codex_sessions(socket_path):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import unix_connect

    path = Path(socket_path)
    if not path.is_absolute():
        raise ValueError("Provide an absolute Codex App Server socket path.")
    info = path.stat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError("Select a Codex App Server socket owned by the current user.")

    deadline = time.monotonic() + 3
    try:
        with unix_connect(path=str(path), open_timeout=1, close_timeout=0.25, max_size=1024 * 1024) as connection:
            request_id = 0

            def read(method, **params):
                nonlocal request_id
                request_id += 1
                connection.send(json.dumps({"id": request_id, "method": method, "params": params}))
                while (remaining := deadline - time.monotonic()) > 0:
                    reply = json.loads(connection.recv(timeout=remaining))
                    if reply.get("id") != request_id:
                        continue
                    result = reply.get("result")
                    if not isinstance(result, dict):
                        raise ValueError("Codex refused the metadata request.")
                    return result
                raise TimeoutError("Codex metadata read timed out.")

            read("initialize", clientInfo={"name": "pitwall", "title": "Pitwall", "version": "0.1.0"})
            connection.send('{"method":"initialized"}')
            page = read("thread/loaded/list", limit=20)
            ids = dict.fromkeys(page["data"])
            while page.get("nextCursor"):
                page = read("thread/loaded/list", limit=20, cursor=page["nextCursor"])
                ids.update(dict.fromkeys(page["data"]))

            sessions = []
            for thread_id in ids:
                if not isinstance(thread_id, str) or not 1 <= len(thread_id) <= 128:
                    raise ValueError("Codex returned an invalid conversation ID.")
                thread = read("thread/read", threadId=thread_id, includeTurns=False)["thread"]
                if thread["id"] != thread_id:
                    raise ValueError("Codex returned a different conversation.")
                status = thread["status"]
                kind = status["type"]
                if kind == "notLoaded":
                    continue
                state = {"idle": "idle", "active": "working", "systemError": "failed"}.get(kind)
                if kind == "active" and any(flag in ("waitingOnApproval", "waitingOnUserInput")
                                            for flag in status.get("activeFlags", ())):
                    state = "asking"
                folder = Path(thread["cwd"])
                name = thread.get("name") or folder.name or "Codex"
                name = "".join(char for char in name[:100] if char.isprintable()).strip() or "Codex"
                sessions.append(({"source": "codex-app-server", "id": thread_id, "agent": "codex",
                                  "conversation": thread_id, "name": name, "state": state}, folder))
            return sessions
    except (WebSocketException, KeyError, TypeError, AttributeError) as error:
        raise OSError("Could not read Codex App Server metadata.") from error
