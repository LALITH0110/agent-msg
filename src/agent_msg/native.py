"""Discover live local terminal sessions and use their own inboxes on macOS."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

from agent_msg.accounts import NAME, Account, accounts

# What the two CLIs tell their child processes about the session they belong to.
IDENTITY = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@dataclass(frozen=True)
class Terminal:
    account: Account
    session: str
    pid: int
    ancestors: frozenset
    project: str
    inbox: Path | None = None
    label: str = ""

    @property
    def name(self):
        return self.account.session_name(self.session[:8] if self.inbox else self.session[-8:])


@dataclass(frozen=True)
class Process:
    parent: int
    started: str
    command: str
    terminal: bool
    daemon: bool


def _lines(*args):
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3,
            # Claude Code records start times in this form. lsof needs UTF-8 to print accented paths.
            env={**os.environ, "LC_ALL": "C" if args[0] == "ps" else "en_US.UTF-8", "TZ": "UTC"},
        )
    except subprocess.TimeoutExpired:
        raise OSError(f"{args[0]} timed out while checking active terminals") from None
    if result.returncode and (args[0] == "ps" or "permitted" in result.stderr):
        raise OSError(f"Allow {args[0]} to list your local terminals, then retry")
    return result.stdout.splitlines()


def _processes():
    table = {}
    for line in _lines("ps", "-U", str(os.getuid()), "-o", "pid=,ppid=,tty=,lstart=,comm="):
        fields = line.split(None, 8)
        if len(fields) == 9:
            table[int(fields[0])] = Process(
                int(fields[1]),
                " ".join(fields[3:8]),
                Path(fields[8]).name,
                fields[2] != "??",
                "/packages/app-server-daemon/" in fields[8],
            )
    return table


def _ancestors(table, pid):
    # An npm install puts a node process between the CLI and the terminal that started it.
    found = set()
    while pid in table and table[pid].parent not in found:
        pid = table[pid].parent
        found.add(pid)
    return frozenset(found)


def _claude(account, path, table):
    try:
        pid = int(path.stem)
        process = table[pid]
        record = json.loads(path.read_bytes())
        inbox = Path(record["messagingSocketPath"])
        label = record.get("name") or ""
        # A leftover file can name a process ID that something else uses now.
        if (
            not process.terminal
            or record["pid"] != pid
            or " ".join(record["procStart"].split()) != process.started
            or record["kind"] != "interactive"
            or record["entrypoint"] != "cli"
            or not UUID.fullmatch(record["sessionId"])
            or inbox.name != f"{pid}.sock"
            or not inbox.is_absolute()
            or not inbox.is_socket()
            or inbox.stat().st_uid != os.getuid()
            or inbox.parent.stat().st_uid != os.getuid()
            or inbox.parent.stat().st_mode & 0o077
        ):
            return None
        return Terminal(
            account,
            record["sessionId"],
            pid,
            _ancestors(table, pid),
            Path(record["cwd"]).name,
            inbox,
            label if NAME.fullmatch(label) else "",
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _files(pids, *filters):
    pid = None
    for line in _lines("lsof", "-nP", "-a", "-p", ",".join(map(str, pids)), *filters, "-Fpn"):
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid in pids:
            yield pid, Path(line[1:])


def _clients(pids, servers):
    # A daemon retains writer locks after a TUI exits. Check both ends of its live socket.
    devices = {}
    connections = {}
    pid = device = None
    for line in _lines("lsof", "-nP", "-a", "-p", ",".join(map(str, pids)), "-U", "-Fpdn"):
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("d"):
            device = line[1:]
        elif line.startswith("n"):
            if pid in servers and device and "/codex-daemon-" in line:
                devices[device] = pid
            elif pid in pids and pid not in servers and line.startswith("n->"):
                connections[line[3:]] = pid
            device = None
    clients = {}
    for dest, pid in connections.items():
        if dest in devices:
            clients.setdefault(devices[dest], set()).add(pid)
    return clients


def _codex(table, warnings):
    # lsof prints real paths, and an account folder can be a link.
    roots = {
        account.folder.resolve() / "thread-writer-locks": account
        for account in accounts().values()
        if account.tool == "codex"
    }
    pids = {
        pid
        for pid, process in table.items()
        if process.command == "codex" and (process.terminal or process.daemon)
    }
    servers = {pid for pid in pids if not table[pid].terminal}
    filters = [arg for root in roots if root.is_dir() for arg in ("+d", str(root))]
    if not pids or not filters:
        return
    projects = dict(_files(pids, "-d", "cwd"))
    threads = {}
    for pid, path in _files(pids, *filters):
        if path.parent not in roots or path.suffix != ".lock" or not UUID.fullmatch(path.stem):
            continue
        # Codex also owns locks for internal workers. Only a TUI has this matching entry.
        if (path.parent.parent / "tui-thread-reference-capabilities" / path.stem).is_file():
            threads.setdefault(pid, []).append((roots[path.parent], path.stem))
    clients = _clients(pids, servers) if servers & threads.keys() else {}
    for pid, active in threads.items():
        if pid in servers:
            connected = clients.get(pid, set())
            if not connected:
                continue
            if len(connected) != 1 or len(active) != 1:
                warnings.append(
                    f"{active[0][0].name} has multiple shared threads or clients. "
                    "Only verified chats are listed"
                )
                continue
            pid = next(iter(connected))
        for account, session in active:
            yield Terminal(account, session, pid, _ancestors(table, pid), projects.get(pid, Path()).name)


def terminals(warnings):
    table = _processes()
    # Go by the session files, because an npm install can run under the name node.
    claude = {
        peer.pid: peer
        for account in accounts().values()
        if account.tool == "claude"
        for path in (account.folder / "sessions").glob("*.json")
        if (peer := _claude(account, path, table))
    }
    yield from claude.values()
    missing = sum(p.command == "claude" and p.terminal and pid not in claude for pid, p in table.items())
    if missing:
        noun = "process" if missing == 1 else "processes"
        warnings.append(
            f"Skipped {missing} Claude {noun} without a verified inbox. "
            "Check that agent-msg accounts lists the account it runs on"
        )
    try:
        yield from _codex(table, warnings)
    except OSError as exc:
        warnings.append(f"Codex discovery unavailable. {exc}")


def is_sender(peer, identity):
    if peer.inbox:
        return str(peer.inbox) == identity.get(
            "CLAUDE_CODE_MESSAGING_SOCKET"
        ) or peer.session == identity.get("CLAUDE_CODE_SESSION_ID")
    return peer.session == identity.get("CODEX_THREAD_ID")


def send(peer, message):
    if peer.inbox:
        # Claude Code keeps the inbox when /clear or /resume switches it to another conversation.
        record = (peer.account.folder / "sessions" / f"{peer.pid}.json").read_bytes()
        try:
            current = json.loads(record)["sessionId"]
        except (ValueError, KeyError, TypeError):
            current = None  # Claude Code is writing it right now.
        if current != peer.session:
            raise OSError("the conversation changed before delivery. No message was sent")
        payload = {"type": "user", "message": {"role": "user", "content": message}}
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(peer.inbox))
            client.sendall(json.dumps(payload, ensure_ascii=False).encode() + b"\n")
        return f"Posted to {peer.name}. Claude controls delivery and may request approval"
    try:
        result = subprocess.run(
            ["codex", "queue", "--thread", peer.session, "--message", message],
            capture_output=True,
            text=True,
            timeout=10,
            env=peer.account.environment(),
        )
    except subprocess.TimeoutExpired:
        raise OSError(f"Queue result unconfirmed. Check {peer.name} before resending") from None
    if result.returncode:
        if "no rollout found" in result.stderr.lower():
            raise OSError(
                f"{peer.name} needs its first prompt in Codex before it can receive queued messages"
            )
        raise OSError(result.stderr.strip() or f"Codex could not queue the message for {peer.name}")
    return f"Queued for {peer.name} via Codex"
