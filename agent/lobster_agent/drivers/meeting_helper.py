"""Local bridge to the installed 龙虾脑会议助手. No task-supplied paths or scripts."""
from __future__ import annotations

import json
import os
import re
import secrets
import socket
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

BUNDLE = "local.lobster.meeting.control"
CLIENT = "/Applications/TencentMeeting.app"
PERSONAL_ROOM = Path.home() / "Library/Application Support/LobsterBrain/personal-meeting"


class HelperError(Exception):
    pass


def personal_room_number() -> str:
    """Read a local, owner-only setting. Never accept the destination from a task."""
    try:
        info = PERSONAL_ROOM.lstat()
        if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and not info.st_mode & 0o077 and info.st_size <= 12):
            number = PERSONAL_ROOM.read_text(encoding="ascii").strip()
            if re.fullmatch(r"[0-9]{10}", number):
                return number
    except (OSError, UnicodeError):
        pass
    raise HelperError("ERR_PERSONAL_ROOM")


def save_personal_room(number: str) -> None:
    if not re.fullmatch(r"[0-9]{10}", number):
        raise HelperError("ERR_PERSONAL_ROOM")
    folder = PERSONAL_ROOM.parent
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise HelperError("ERR_PERSONAL_ROOM")
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            try:
                tmp.write(number.encode("ascii"))
                tmp.flush()
                os.replace(tmp.name, PERSONAL_ROOM)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    except OSError as exc:
        raise HelperError("ERR_PERSONAL_ROOM") from exc


def find_helper() -> Optional[Path]:
    configured = os.environ.get("LOBSTER_MEETING_HELPER")
    try:
        if configured:
            path = Path(configured).expanduser().resolve()
        else:
            rows = subprocess.run(
                ["/usr/bin/mdfind", f'kMDItemCFBundleIdentifier == "{BUNDLE}"'],
                check=True, capture_output=True, text=True, timeout=3,
            ).stdout.splitlines()
            if len(rows) != 1:
                return None
            path = Path(rows[0])
        if not (path / "Contents/MacOS/LobsterMeeting").is_file():
            return None
        subprocess.run(
            ["/usr/bin/codesign", "--verify", f'-R=identifier "{BUNDLE}"', str(path)],
            capture_output=True, check=True, timeout=3,
        )
        return path
    except (OSError, subprocess.SubprocessError):
        return None


class MeetingHelper:
    def __init__(self, path: Path):
        self.path = path

    def check(self) -> Dict[str, Any]:
        return self._call({"kind": "check"}).get("check", {})

    def execute(self, kind: str, code: str, permit: Callable[[bool], None],
                route: str = "native") -> Dict[str, Any]:
        if kind == "meeting_join" and re.fullmatch(r"[0-9]{9,11}", code):
            payload = {"kind": kind, "number": code}
            if route == "form":
                payload.update(assisted=True, openForm=True)
            elif route == "direct":
                payload["direct"] = True
        elif kind == "meeting_create" and not code:
            payload = {"kind": kind}
        else:
            raise HelperError("ERR_MEETING_CODE")
        return self._call(payload, permit)

    def _call(self, payload: dict, permit: Optional[Callable[[bool], None]] = None) -> dict:
        # The helper requires this precise path shape, a same-user peer and newline JSON.
        root = Path("/tmp") / ("lbmeeting-" + secrets.token_hex(3))
        endpoint = root / "control"
        try:
            root.mkdir(mode=0o700)
        except OSError as exc:
            raise HelperError("ERR_HELPER") from exc
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(str(endpoint))
                server.listen(1)
                server.settimeout(5)
                subprocess.run(
                    ["/usr/bin/open", "-n", "-g", str(self.path), "--args", str(endpoint)],
                    timeout=5, check=True, capture_output=True,
                )
                conn, _ = server.accept()
                with conn, conn.makefile("rb") as stream:
                    conn.settimeout(6)
                    conn.sendall(json.dumps(payload).encode() + b"\n")
                    end = time.monotonic() + (36 if permit else 5)
                    submitted = False
                    while time.monotonic() < end:
                        message = json.loads(stream.readline(16384))
                        if not isinstance(message, dict):
                            break
                        if "error" in message:
                            raise HelperError(str(message["error"]))
                        if "permit" in message:
                            submit = message["permit"] == "submit"
                            if not permit or (not submit and message["permit"] is not True) or (submit and submitted):
                                break
                            permit(submit)
                            submitted = submitted or submit
                            conn.sendall(b'{"go":true}\n')
                        elif message.get("beat") or "step" in message:
                            continue
                        else:
                            if permit and not submitted and "result" in message:
                                break
                            return message
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise HelperError("ERR_HELPER") from exc
        finally:
            endpoint.unlink(missing_ok=True)
            root.rmdir()
        raise HelperError("ERR_HELPER")
