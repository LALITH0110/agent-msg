"""Real conversations between signed-in sessions. They spend tokens, so they run only when asked.

AGENT_MSG_LIVE names two Claude Code accounts and one Codex account from `agent-msg accounts`.
The two Claude accounts can be the same one. AGENT_MSG_PROJECT is a folder that all of them
already trust. It defaults to this repository.

    AGENT_MSG_LIVE="claude claude codex" python3 -m unittest -v tests/test_live.py
"""

import json
import os
import re
import secrets
import shlex
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_agent_msg import CLI, ROOT, Terminal  # noqa: E402

from agent_msg import bridge  # noqa: E402
from agent_msg.accounts import VARIABLE, accounts, default_folder  # noqa: E402

LIVE = os.getenv("AGENT_MSG_LIVE", "").split()
PROJECT = os.getenv("AGENT_MSG_PROJECT", str(ROOT))
# The full path keeps an installed copy of agent-msg out of the test.
ALLOW = json.dumps({"permissions": {"allow": [f"Bash({CLI}:*)"]}})
CLAUDE = ["--model", "sonnet", "--effort", "low", "--permission-mode", "default", "--strict-mcp-config"]
CLAUDE += ["--setting-sources", "project", "--tools", "Bash", "--settings", ALLOW]
# The defaults for a trusted folder, whatever the account's own settings are.
CODEX = ["-c", 'model_reasoning_effort="low"', "--sandbox", "workspace-write"]
CODEX += ["--ask-for-approval", "on-request"]


@unittest.skipUnless(LIVE, "set AGENT_MSG_LIVE to spend tokens on real conversations")
class Live(Terminal):
    def prepare(self):
        self.env["PATH"] = f"{ROOT}{os.pathsep}{os.environ['PATH']}"
        self.first, self.second, self.codex = (accounts()[name] for name in LIVE)
        text = self.run_command(CLI, "instructions").strip().replace("agent-msg", CLI)
        self.options = {"claude": [*CLAUDE, "--append-system-prompt", text], "codex": CODEX}

    def start(self, name, account):
        options = self.options[account.tool]
        command = [CLI, "start", "--detach", name, account.name, "--", *options]
        self.run_command("sh", "-c", f"cd {shlex.quote(PROJECT)} && {shlex.join(command)}")

    def sessions(self, *names):
        # The Codex editor appears before the CLI registers its thread.
        end = time.monotonic() + 20
        found = {}
        while time.monotonic() < end:
            rows = [row.split() for row in self.run_command(CLI, "list").splitlines()[1:]]
            found = {row[0]: row for row in rows if row[0] in names}
            if len(found) == len(names) and all(len(row[3]) == 36 for row in found.values()):
                return found
            time.sleep(0.3)
        self.fail(f"CLI sessions not ready: {found}")

    def prompt(self, name, text):
        self.tmux("send-keys", "-t", f"={name}:", "-l", text)
        self.wait_for(name, re.escape(text.split()[-1]))
        # Both editors take fast typing for a paste and ignore an Enter that follows at once.
        self.close_notice(name)
        self.tmux("send-keys", "-t", f"={name}:", "Enter")

    def close_notice(self, name, seconds=1):
        # Codex can open with a notice some seconds after its prompt. No message is typed while it is open.
        end = time.monotonic() + seconds
        while "esc dismiss" not in self.screen(name):
            if time.monotonic() > end:
                return
            time.sleep(0.2)
        self.tmux("send-keys", "-t", f"={name}:", "Escape")
        time.sleep(0.5)

    def ask(self, sender, recipient, back, x, y):
        # Only the asking agent gets the question. The answer must travel on its own.
        self.prompt(
            sender,
            f"Use only {CLI} to ask {recipient} what {x} plus {y} is. Ask for an answer of only the "
            f"number, sent back with {CLI} to {back}. End your turn after sending. When the answer "
            "arrives, say RECEIVED and its value. Do not send an acknowledgment.",
        )

    def test_named_sessions(self):
        for name, account in [("claude-a", self.first), ("claude-b", self.second), ("codex-a", self.codex)]:
            self.start(name, account)
        names = ("claude-a", "claude-b", "codex-a")
        for name in names:
            self.wait_for(name, r"^[❯›] ", timeout=30)
        sessions = self.sessions(*names)
        for row in sessions.values():
            self.assertTrue(row[2].startswith("%"))
            self.assertEqual(row[4], "empty")
        marker = self.tmux("display-message", "-pt", "=codex-a:", "#{@agent_msg}").strip()
        outbox = Path("/tmp") / f"agent-msg-{os.getuid()}" / marker.split("/")[-1]
        with self.assertRaisesRegex(OSError, "different session"):
            bridge.request(outbox, [None, sessions["codex-a"][3], ["list"]])
        with self.assertRaisesRegex(OSError, "invalid mailbox request"):
            bridge.request(outbox, None)
        self.run_command(CLI, "start", "--detach", "claude-a", self.first.name, ok=False)
        self.run_command(CLI, "claude-", "prefix must not match", ok=False)
        self.tmux("send-keys", "-t", "=claude-b:", "-l", "draft in progress")
        self.wait_for("claude-b", "^❯ draft in progress")
        self.run_command(CLI, "claude-b", "should be refused", ok=False)
        self.assertIn("draft in progress", self.screen("claude-b"))
        self.tmux("send-keys", "-t", "=claude-b:", "C-u")
        self.tmux("copy-mode", "-t", "=claude-b:")
        self.run_command(CLI, "claude-b", "should be refused", ok=False)
        self.tmux("send-keys", "-X", "-t", "=claude-b:", "cancel")

        self.prompt("codex-a", "Run only sleep 12 in the foreground now. Then say FIRST_DONE and stop.")
        self.wait_for("codex-a", r"Running sleep 12", timeout=60)
        text = "Print only the last two lines below. No tools.\nblue fern\ncafé ✨"
        self.assertIn("Queued", self.run_command(CLI, "codex-a", "-", stdin=text))
        self.assertIn("1 pending", self.run_command(CLI, "list"))
        screen = self.wait_for("codex-a", r"^• blue fern\s+café ✨", timeout=120)
        self.assertLess(screen.index("• FIRST_DONE"), screen.index("› [message from terminal] Print only"))

        for sender, recipient, x, y in [
            ("claude-a", "codex-a", 37, 48),
            ("codex-a", "claude-b", 69, 12),
            ("claude-b", "claude-a", 34, 25),
        ]:
            self.ask(sender, recipient, sender, x, y)
            self.wait_for(recipient, rf"^[❯›] \[message from {sender}\].*{x}", timeout=120)
            self.wait_for(sender, rf"^[❯›] \[message from {recipient}\]\s*{x + y}\b", timeout=120)
            self.wait_for(sender, rf"^[⏺•] RECEIVED\W+{x + y}\b", timeout=120)
        for row in self.run_command(CLI, "list").splitlines():
            if row.startswith(tuple(f"{name} " for name in names)):
                self.assertNotIn("unconfirmed", row)
        self.assertNotIn("agent-msg-", self.tmux("list-buffers", "-F", "#{buffer_name}"))

    def test_ordinary_terminals(self):
        label = "qa-" + secrets.token_hex(6)
        folders = {
            account.tool: f"{VARIABLE[account.tool]}={account.folder}"
            for account in (self.first, self.codex)
            if account.folder != default_folder(account.tool)
        }
        claude = ["env", folders.get("claude", "_="), "claude", "--name", label, *self.options["claude"]]
        codex = f"{folders.get('codex', '')} codex {shlex.join(CODEX)}"
        # No personal shell setup, so only the printed function makes Codex reachable.
        shell = ["zsh", "-f", "-c", f'eval "$(agent-msg shell-init)"; {codex}']
        for pane, command in ("raw-claude", claude), ("raw-codex", shell):
            self.tmux("new-session", "-d", "-x", "136", "-y", "40", "-s", pane, "-c", PROJECT, *command)
        self.wait_for("raw-claude", "^❯ ", timeout=30)
        pattern = rf"\[({self.codex.name}-[0-9a-f]{{8}})\]"
        outer = self.wait_for("raw-codex", pattern, timeout=30)
        (codex,) = set(re.findall(pattern, outer))
        self.wait_for("raw-codex", "^› ", timeout=20)
        self.close_notice("raw-codex", 12)
        self.sessions(codex)
        rows = self.run_command(CLI, "list").splitlines()
        (claude_row,) = (row.split() for row in rows if row.endswith(" " + label))
        (codex_row,) = (row.split() for row in rows if row.startswith(codex + " "))
        claude, claude_id, codex_id = claude_row[0], claude_row[3], codex_row[3]
        self.assertEqual(claude_row[4], "native")
        self.assertEqual(codex_row[1], self.codex.name)
        self.ask("raw-claude", f"Codex session {codex_id}", "your short sender name", 86, 41)
        self.wait_for("raw-codex", rf"^› \[message from {claude}\]", timeout=120)
        self.wait_for("raw-claude", rf"\[message from {codex}\].*127", timeout=120)
        self.wait_for("raw-claude", r"^⏺ RECEIVED\W+127", timeout=120)
        self.ask("raw-codex", f"Claude session {claude_id}", "your short sender name", 42, 24)
        self.wait_for("raw-claude", rf"\[message from {codex}\].*42", timeout=120)
        self.wait_for("raw-codex", rf"^› \[message from {claude}\].*66", timeout=120)
        self.wait_for("raw-codex", r"^• RECEIVED\W+66", timeout=120)

        # Mail for a chat that /new replaced must not reach the new one.
        self.prompt("raw-codex", "Run only sleep 8 in the foreground, then say SWITCH_READY and stop.")
        self.wait_for("raw-codex", "Running sleep 8", timeout=60)
        self.assertIn("Queued", self.run_command(CLI, codex_id, "OLD_CHAT_ONLY"))
        self.tmux("send-keys", "-t", "=raw-codex:", "-l", "/new")
        self.wait_for("raw-codex", r"^• SWITCH_READY", timeout=60)
        self.tmux("send-keys", "-t", "=raw-codex:", "Enter")
        end = time.monotonic() + 15
        row = []
        while time.monotonic() < end and "canceled" not in row:
            row = self.sessions(codex)[codex]
            time.sleep(0.25)
        self.assertIn("canceled", row)
        self.assertNotEqual(row[3], codex_id)
        self.assertNotIn("OLD_CHAT_ONLY", self.screen("raw-codex"))
        self.assertIn("no running agent", self.run_command(CLI, codex_id, "stale target", ok=False))
        self.tmux("kill-session", "-t", "=raw-claude")
        self.tmux("kill-session", "-t", "=raw-codex")
        time.sleep(1)
        for session in (claude_id, row[3]):
            self.assertIn("no running agent", self.run_command(CLI, session, "stale target", ok=False))


if __name__ == "__main__":
    unittest.main()
