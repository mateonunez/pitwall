"""Discover supported agent commands in the selected terminal host."""

import json
import os
import shutil
import subprocess
import sys


AGENTS = {"codex": "Codex", "claude": "Claude", "hermes": "Hermes"}


def discover_agents(env):
    setting = subprocess.run(
        ["tmux", "show-environment", "-g", "PATH"], env=env, stdin=subprocess.DEVNULL,
        capture_output=True, check=True, timeout=3, encoding="utf-8", errors="replace",
    ).stdout.removesuffix("\n")
    paths = setting.removeprefix("PATH=").split(os.pathsep) if setting.startswith("PATH=") else []
    search = os.pathsep.join(part for part in paths if os.path.isabs(part))
    return {agent: path for agent in AGENTS if search and (path := shutil.which(agent, path=search))}


def agent_choices(found):
    return [{"id": agent, "label": AGENTS[agent]} for agent in found]


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--json"]):
        sys.exit("usage: pitwall agents [--json]")
    try:
        choices = agent_choices(discover_agents(os.environ))
    except (OSError, subprocess.SubprocessError):
        sys.exit("pitwall agents: could not read PATH from the selected tmux server")
    if sys.argv[1:]:
        print(json.dumps(choices))
    else:
        for choice in choices:
            print(f"{choice['id']}\t{choice['label']}")
