"""Find the Claude Code and Codex accounts on this Mac."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from agent_msg import Error

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}")
RESERVED = {"start", "list", "attach", "accounts", "instructions", "shell-init", "help", "terminal"}
VARIABLE = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
# A folder such as ~/.claude-work is an account if the tool has written one of these files in it.
SIGNS = {"claude": [".claude.json"], "codex": ["auth.json", "config.toml"]}


@dataclass(frozen=True)
class Account:
    name: str
    tool: str
    folder: Path

    def session_name(self, suffix):
        return f"{self.name[:39]}-{suffix}"

    def environment(self):
        """The current environment, pointed at this account instead of the caller's."""
        # An agent's own variables would tie the new process to the session that started it.
        inside_agent = "CLAUDECODE" in os.environ or "CODEX_THREAD_ID" in os.environ
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in VARIABLE.values() and not (inside_agent and key.startswith(("CLAUDE", "CODEX")))
        }
        # Claude Code treats its default folder as another account when the variable names it.
        if self.folder != default_folder(self.tool):
            env[VARIABLE[self.tool]] = str(self.folder)
        return env


def default_folder(tool):
    return Path.home() / f".{tool}"


def file():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "agent-accounts.json"


def _natural(folder):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", folder.name)]


def _found():
    for tool, signs in SIGNS.items():
        default = default_folder(tool)
        others = [
            folder
            for folder in Path.home().glob(f".{tool}*")
            if folder != default and any((folder / sign).is_file() for sign in signs)
        ]
        seen = set()
        for folder in [default] * default.is_dir() + sorted(others, key=_natural):
            if folder.resolve() not in seen:  # A link to an account is not another account.
                seen.add(folder.resolve())
                yield Account(re.sub(r"[^a-zA-Z0-9_-]+", "-", folder.name[1:])[:48], tool, folder)


def _listed(text):
    try:
        entries = json.loads(text)["accounts"]
        for entry in entries:
            name, tool = entry["name"], entry["tool"]
            if tool not in VARIABLE:
                continue  # Usage Meter reads the same file and knows more tools.
            if not NAME.fullmatch(name) or name in RESERVED:
                raise Error(f"{name!r} can't be an account name. Use letters, digits, _ and -")
            folder = Path(entry.get("folder") or default_folder(tool)).expanduser()
            if not folder.is_absolute():
                raise Error(f"the folder of {name!r} must start with / or ~")
            yield Account(name, tool, folder)
    except Error:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        example = '{"accounts": [{"name": "work", "tool": "claude", "folder": "~/.claude-work"}]}'
        raise Error(f"expected {example}") from None


@cache
def accounts():
    """Every account by name, from the accounts file if there is one, otherwise from the home folder."""
    path = file()
    try:
        found = list(_listed(path.read_text()))
    except FileNotFoundError:
        found = list(_found())
    except Error as problem:
        raise Error(f"{path}: {problem}") from None
    by_name = {}
    for account in found:
        if account.name in by_name:
            raise Error(f"two accounts are called {account.name!r}. Give each its own name in {path}")
        if any(account.folder.resolve() == other.folder.resolve() for other in by_name.values()):
            raise Error(f"the folder of {account.name!r} is in {path} twice")
        by_name[account.name] = account
    return by_name
