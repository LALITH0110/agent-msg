"""A session's child can request a peer list or a message without direct tmux access."""

import fcntl
import json
import os
import secrets
import select
import stat
import threading
import time
from pathlib import Path

MAX_BYTES = 32768


def request(folder, args):
    folder = Path(folder)
    reply = folder / secrets.token_hex(12)
    end = time.monotonic() + 15

    def remaining():
        if time.monotonic() > end:
            raise OSError("no response from launcher. Check the target before resending")
        return end - time.monotonic()

    os.mkfifo(reply, 0o600)
    try:
        with os.fdopen(os.open(reply, os.O_RDWR), "rb", buffering=0) as response:
            rest = json.dumps([reply.name, args], ensure_ascii=False).encode() + b"\n"
            fd = os.open(folder / "requests", os.O_WRONLY | os.O_NONBLOCK)
            with os.fdopen(fd, "wb", buffering=0) as stream, (folder / "write.lock").open("rb") as lock:
                while not _locked(lock):
                    time.sleep(min(0.05, remaining()))
                while rest:
                    select.select([], [stream], [], remaining())
                    rest = rest[stream.write(rest) or 0 :]
            answer = b""
            while not answer.endswith(b"\n"):
                if select.select([response], [], [], remaining())[0]:
                    answer += response.read(65536)
            success, result = json.loads(answer)
            if not success:
                raise OSError(result)
            return result
    finally:
        reply.unlink(missing_ok=True)


def _locked(file):
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def listen(folder, dispatch):
    (folder / "write.lock").touch(mode=0o600)
    os.mkfifo(folder / "requests", 0o600)
    requests = os.fdopen(os.open(folder / "requests", os.O_RDWR), "rb")

    def serve():
        for line in requests:
            try:
                nonce, args = json.loads(line)
                if not isinstance(nonce, str) or len(nonce) != 24 or not nonce.isalnum():
                    continue
                fd = os.open(folder / nonce, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                with os.fdopen(fd, "wb") as reply:
                    if not stat.S_ISFIFO(os.fstat(fd).st_mode):
                        continue
                    os.set_blocking(fd, True)  # A long list does not fit into the pipe at once.
                    try:
                        answer = [True, dispatch(args)]
                    except (ValueError, OSError) as err:
                        answer = [False, str(err)]
                    except Exception:
                        answer = [False, "invalid mailbox request"]
                    reply.write(json.dumps(answer).encode() + b"\n")
            except (ValueError, TypeError, OSError):
                continue

    threading.Thread(target=serve, daemon=True).start()
