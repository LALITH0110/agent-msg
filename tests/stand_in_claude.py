"""Announces itself the way a Claude Code session does, then prints the messages it receives.

Usage: stand_in_claude.py ACCOUNT_FOLDER LABEL SESSION_ID [START_TIME]
"""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

folder, label, session = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
pid = os.getpid()
started = subprocess.run(
    ["ps", "-o", "lstart=", "-p", str(pid)],
    env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
    capture_output=True,
    text=True,
    check=True,
).stdout.strip()
inbox = folder / "inbox" / f"{pid}.sock"
inbox.parent.mkdir(mode=0o700, exist_ok=True)
server = socket.socket(socket.AF_UNIX)
server.bind(str(inbox))
server.listen()
record = {
    "pid": pid,
    "sessionId": session,
    "cwd": os.getcwd(),
    "procStart": sys.argv[4] if len(sys.argv) > 4 else started,
    "kind": "interactive",
    "entrypoint": "cli",
    "messagingSocketPath": str(inbox),
    "name": label,
}
(folder / "sessions").mkdir(exist_ok=True)
(folder / "sessions" / f"{pid}.json").write_text(json.dumps(record))
print(f"ready {inbox}", flush=True)
while True:
    connection, _ = server.accept()
    print(json.loads(connection.makefile().readline())["message"]["content"], flush=True)
