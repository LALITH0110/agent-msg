# agent-msg

Let Claude Code and Codex sessions on the same Mac send each other messages.

I could not send a message from Claude Code to Codex, so I made this.

Ask one agent to check something with the other. The question shows up in the other chat, and the answer comes back to the chat that asked:

```text
You, in Claude Code     Ask the Codex session in my other terminal which port the API uses now.

Codex receives          [message from claude-1a2b3c4d] Which port does the API use now?

Claude Code receives    [message from codex-9f8e7d6c] 8081, since the last commit.
```

Messages stay on your Mac. There is no server, no account and no background service. Both agents still talk to their own model providers as usual.

Claude Code sessions can already [message each other](https://code.claude.com/docs/en/cross-session-messaging). agent-msg adds Codex, in both directions, and lets you send a message from any shell.

## Install

You need:

- macOS, and Python 3.9 or later (the one in Apple's command line tools is enough)
- Claude Code 2.1.224 or later, Codex 0.180.0 or later, or both
- [tmux](https://github.com/tmux/tmux) for Codex chats and for `agent-msg start`: `brew install tmux`

1. Press the green **Code** button on this page and copy the address. In Terminal, type `git clone`, a space, paste the address, and press Return. Then install the command with [uv](https://docs.astral.sh/uv/) (`pipx install` works the same way):

   ```sh
   uv tool install ./agent-msg
   ```

   Without uv, link it into a folder on your `PATH` instead:

   ```sh
   ln -s "$PWD/agent-msg/agent-msg" ~/.local/bin/agent-msg
   ```

2. For Codex, add this line to `~/.zshrc` or `~/.bashrc`, then open a new terminal:

   ```sh
   eval "$(agent-msg shell-init)"
   ```

   If you already have your own shell function called `codex`, it stays as it is. To use agent-msg with it, give it another name, for example `codex-work() { CODEX_HOME=~/.codex-work codex "$@"; }`.

3. Tell your agents how to use it:

   ```sh
   agent-msg instructions >> ~/.claude/CLAUDE.md
   agent-msg instructions >> ~/.codex/AGENTS.md
   ```

Claude Code asks before it runs `agent-msg`. To allow it for good, add `"Bash(agent-msg:*)"` to `permissions.allow` in `~/.claude/settings.json`. Agents can then list sessions and send messages, but not open sessions. agent-msg refuses that when an agent asks.

If you use more than one account, each account's own folder needs the instructions and the permission.

## Try it

1. Open `claude` in one terminal and `codex` in another.
2. Run `agent-msg list` in a third. It shows both sessions, their projects and their IDs.
3. Tell Claude: "Ask the Codex session what 79 plus 64 is, and have it send the answer back to you."

## Commands

```sh
agent-msg list                                      # the open sessions
agent-msg codex-9f8e7d6c 'Is the migration done?'   # send a message
agent-msg claude-1a2b3c4d - < notes.txt             # send a file or several lines
agent-msg accounts                                  # the accounts found on this Mac
```

The target is a session's name or full ID from the list, or the name a Claude Code session has in the last column. An account name such as `codex` works too when only one of its sessions is open. agent-msg refuses anything that could mean more than one session. It never guesses.

A message sent from a shell arrives as `[message from terminal]`. A shell can't receive the answer, so the agent shows it in its own chat.

You can also open sessions under names you choose, which is handy for sessions that run in the background:

```sh
agent-msg start reviewer codex
agent-msg start --detach writer claude -- --model sonnet
agent-msg attach writer
```

Run `start` in your project folder. Leave such a session with Ctrl-b, then d. It keeps running until you exit the agent. An ordinary `codex` chat ends when you close its terminal, as always.

## Accounts

agent-msg finds your accounts by itself:

- Claude Code: `~/.claude`, and every folder in your home folder whose name starts with `.claude` and that has a `.claude.json` file in it
- Codex: `~/.codex`, and every folder whose name starts with `.codex` and that has an `auth.json` or `config.toml` file in it

To choose the accounts and their names yourself, create `~/.config/agent-accounts.json`. Then only the accounts in this file are used.

```json
{
  "accounts": [
    { "name": "work", "tool": "claude", "folder": "~/.claude-work" },
    { "name": "personal", "tool": "claude" },
    { "name": "codex", "tool": "codex" }
  ]
}
```

`folder` is the account's settings folder. Leave it out for the normal one (`~/.claude` or `~/.codex`). [Usage Meter](../../../usage-meter), a menu bar app that shows how much of each plan is used, reads the same file.

## How a message gets there

**Claude Code** has an inbox for each session, and agent-msg writes to it. `Posted` means the inbox took the message. Claude Code then decides what to do with it. If you turned permission prompts off in that session, it holds the message until you approve it.

**Codex** works differently. The line you added to your shell opens each ordinary `codex` chat inside its own small tmux session, and agent-msg types the message there when Codex is idle and its prompt is empty.

- It looks at the screen before it types. It never types over a draft, into a dialog or a pop-up, or while you scroll back.
- Messages for a busy chat wait, up to 32 of them. `agent-msg list` shows how many.
- `Submitted` means the message was entered. If agent-msg can't tell, it says so and doesn't try again. Look at the chat before you resend.
- If you start a new chat with `/new`, messages waiting for the old one are canceled.
- Closing the chat drops its waiting messages.
- `codex exec`, `codex login`, read-only chats and other special forms run exactly as before. `AGENT_MSG_OFF=1 codex` skips agent-msg once.

A Codex chat that was opened without the shell line gets messages through `codex queue`. It may need its first prompt before that works.

A message is plain text of up to 32 KiB.

## Permissions and safety

- A message is only text. It can't approve anything, and the receiving agent keeps its own permission prompts and sandbox.
- The label tells the agent who to answer. It is not proof of who wrote the message: any program that runs under your user can send one. Treat a message like text from a web page, not like an order from you.
- `agent-msg start` lets Claude run `agent-msg` without asking, and starts Codex in its `workspace-write` sandbox unless you choose another one.
- To find sessions, agent-msg reads your process list, Claude Code's session records, and which chats your Codex programs have open. In the Codex chats and named sessions it opened, it also reads the visible screen. It doesn't read saved conversations or credentials.
- While a message is on its way, its text is visible in your Mac's process list. `agent-msg NAME - < file` avoids that, except for chats that need `codex queue`.

## If something doesn't work

- **A session is missing.** Check that `agent-msg accounts` lists its account. A Codex chat that was open before you installed agent-msg may have to be reopened.
- **"has no empty prompt."** The chat has a draft, a dialog or a pop-up open. Close it and send again.
- **It stopped working after an update.** agent-msg recognizes a prompt by its look, and an update of Codex or Claude Code can change that. It then refuses to type instead of typing blindly. Please open an issue with the version you use.

It works on macOS only. Linux would need its own way to find sessions.

## Remove it

Delete the `eval` line from your shell file and the instructions from `CLAUDE.md` and `AGENTS.md`. Then run `uv tool uninstall agent-msg`, or delete the link if you used a clone. You can also delete `~/.cache/agent-msg`.

## Development

```sh
python3 -m unittest discover -s tests
uvx ruff check . && uvx ruff format --check .
```

These tests need tmux but no account. They run in an empty home folder with small programs in place of the agents.

The live tests hold real conversations and spend tokens. Name two Claude Code accounts (the same one twice is fine) and one Codex account:

```sh
AGENT_MSG_LIVE="claude claude codex" python3 -m unittest -v tests.test_live
```

## Tested with

macOS 26.7, Claude Code 2.1.358, Codex 0.180.0, tmux 3.8, and Python 3.9, 3.13 and 3.14.

## License

[MIT](LICENSE)

agent-msg is not affiliated with Anthropic or OpenAI.
