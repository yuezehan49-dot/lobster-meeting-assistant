from __future__ import annotations

import json
import platform
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .base import OSDriver
from .meeting_helper import CLIENT, HelperError, MeetingHelper, find_helper


def _module_available(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


class MacOSDriver(OSDriver):
    """Use Launch Services for activation and check visible windows independently of AX."""

    # Window titles may be unavailable without screen recording permission.
    # Inspect only the front app's identity and the presence of a usable window.
    _FRONT_WINDOW = """
    ObjC.import('AppKit')
    ObjC.import('CoreGraphics')
    function run() {
        const app = $.NSWorkspace.sharedWorkspace.frontmostApplication
        if (!app || app.hidden || !app.finishedLaunching) return ''
        const info = $.CGWindowListCopyWindowInfo(
            $.kCGWindowListOptionOnScreenOnly | $.kCGWindowListExcludeDesktopElements, 0)
        const windows = ObjC.deepUnwrap(ObjC.castRefToObject(info))
        const visible = windows.some(w => w.kCGWindowOwnerPID === app.processIdentifier &&
            w.kCGWindowLayer === 0 && w.kCGWindowIsOnscreen && w.kCGWindowAlpha > 0 &&
            w.kCGWindowBounds.Width >= 200 && w.kCGWindowBounds.Height >= 160)
        if (!visible) return ''
        return JSON.stringify({name: ObjC.unwrap(app.localizedName),
                               path: ObjC.unwrap(app.bundleURL.path)})
    }
    """

    def __init__(self) -> None:
        self._meeting_app: Optional[str] = None
        self.meeting_helper: Optional[MeetingHelper] = None
        self.platform_name = f"macOS {platform.mac_ver()[0] or ''}".strip()

    def _find_wemeet_app(self, override: Optional[str] = None) -> Optional[str]:
        candidates = [
            override,
            "/Applications/TencentMeeting.app",
            "/Applications/腾讯会议.app",
            "/Applications/VooV Meeting.app",
            str(Path.home() / "Applications" / "腾讯会议.app"),
            str(Path.home() / "Applications" / "TencentMeeting.app"),
        ]
        for c in candidates:
            if c and Path(c).exists():
                return c
        return None

    def _find_browser(self, preference: str = "edge") -> Optional[str]:
        apps = {
            "edge": "/Applications/Microsoft Edge.app",
            "chrome": "/Applications/Google Chrome.app",
            "safari": "/Applications/Safari.app",
        }
        order = [preference, "chrome", "edge", "safari"]
        for key in order:
            p = apps.get(key)
            if p and Path(p).exists():
                return Path(p).stem
        return None

    def has_accessibility(self) -> bool:
        """Check whether macOS Accessibility (辅助功能) is granted to osascript/Terminal."""
        res = self._osascript(
            'tell application "System Events" to get name of every window of (first application process whose frontmost is true)',
            timeout=2.5,
        )
        return res is not None

    def detect_apps(self, wemeet_override: Optional[str] = None) -> Dict[str, Any]:
        browser = self._find_browser("edge")
        wemeet = self._find_wemeet_app(wemeet_override)
        self._meeting_app = wemeet
        path = find_helper() if wemeet == CLIENT else None
        self.meeting_helper = MeetingHelper(path) if path else None
        scoped = False
        if self.meeting_helper:
            try:
                scoped = self.meeting_helper.check().get("trusted") is True
            except HelperError:
                pass
        ax_ok = scoped if self.meeting_helper else self.has_accessibility()
        return {
            "browser": browser or "default",
            "wemeet": bool(wemeet),
            "wemeetPath": wemeet,
            "meetingHelper": bool(self.meeting_helper),
            "meetingAccessibility": scoped,
            "uia": ax_ok,
            "accessibility": ax_ok,
            "playwright": _module_available("playwright"),
            "pyautogui": _module_available("pyautogui"),
            "pillow": _module_available("PIL"),
        }

    def open_url(self, url: str, browser_preference: str = "edge") -> str:
        browser = self._find_browser(browser_preference)
        if browser:
            subprocess.Popen(["open", "-a", browser, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.6)
            self._osascript(f'tell application "{browser}" to activate', timeout=2.5)
            return browser
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "系统默认浏览器"

    def launch_uri(self, uri: str) -> None:
        cmd = ["open"]
        if uri.startswith("wemeet://") and self._meeting_app and self._meeting_app.endswith(".app"):
            cmd += ["-a", self._meeting_app]
        subprocess.run([*cmd, uri], check=True, capture_output=True, timeout=5)

    def request_personal_room(self, check_task: Callable[[], None]) -> str:
        """Prompt on this Mac only, with no controller input or clipboard access."""
        script = Path(__file__).with_name("personal_room.swift")
        try:
            with subprocess.Popen(
                ["/usr/bin/swift", str(script)], stdout=subprocess.PIPE,
                stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ) as dialog:
                try:
                    deadline = time.monotonic() + 120
                    while time.monotonic() < deadline:
                        try:
                            data, _ = dialog.communicate(timeout=3)
                        except subprocess.TimeoutExpired:
                            check_task()
                            continue
                        if dialog.returncode == 0 and re.fullmatch(rb"[0-9]{10}", data):
                            return data.decode("ascii")
                        break
                finally:
                    if dialog.poll() is None:
                        dialog.terminate()
        except OSError as exc:
            raise HelperError("ERR_PERSONAL_ROOM") from exc
        raise HelperError("ERR_PERSONAL_ROOM")

    def meeting_activity(self) -> bool:
        """Some Tencent clients hide live controls from AX. Only use this to block a duplicate."""
        try:
            assertions = subprocess.run(
                ["/usr/bin/pmset", "-g", "assertions"], capture_output=True,
                text=True, check=True, timeout=2,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        kinds = {}
        for pid, kind in re.findall(
            r'pid (\d+)\(TencentMeeting\):[^\n]*?PreventUserIdle(System|Display)Sleep\s+named: "Describe Activity Type"',
            assertions,
        ):
            kinds.setdefault(pid, set()).add(kind)
        return any(len(pair) == 2 for pair in kinds.values())

    def bring_app_front(self, app_path_or_name: str) -> None:
        # Opening the bundle delivers a reopen event even to an existing process.
        subprocess.run(["open", "-a", app_path_or_name], check=True, capture_output=True, timeout=5)

    def launch_executable(self, exe_path: str, args: Optional[List[str]] = None) -> None:
        if exe_path.endswith(".app") and not args:
            self.bring_app_front(exe_path)
            return
        cmd = ["open", "-a", exe_path] if exe_path.endswith(".app") else [exe_path]
        if args:
            cmd.extend(args)
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def set_clipboard(self, text: str) -> bool:
        try:
            res = subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=3)
            return res.returncode == 0
        except Exception:
            return False

    def get_clipboard(self) -> str:
        try:
            res = subprocess.run(["pbpaste"], capture_output=True, timeout=3)
            if res.returncode == 0:
                return res.stdout.decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        return ""

    def _osascript(self, script: str, timeout: float = 4.0) -> Optional[str]:
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
            if res.returncode == 0:
                return res.stdout.strip()
        except Exception:
            pass
        return None

    def _front_window(self) -> Optional[Dict[str, str]]:
        try:
            res = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", self._FRONT_WINDOW],
                capture_output=True, text=True, timeout=2, check=True,
            )
            if res.stdout.strip():
                return json.loads(res.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        return None

    def wait_window(self, title_patterns: List[str], timeout_sec: float = 10.0) -> Optional[Any]:
        deadline = time.monotonic() + timeout_sec
        patterns = {p.casefold().replace(" ", "") for p in title_patterns}
        while time.monotonic() < deadline:
            front = self._front_window()
            if front and front.get("name") and front.get("path"):
                path = Path(front["path"])
                names = {s.casefold().replace(" ", "") for s in (front["name"], path.stem)}
                if self._meeting_app and self._meeting_app.endswith(".app"):
                    matches = path.resolve() == Path(self._meeting_app).resolve()
                else:
                    matches = bool(names & patterns)
                if matches:
                    # A grant to the helper is not a grant to System Events.
                    return {"process": front["name"], "ax": not self.meeting_helper and self.has_accessibility()}
            time.sleep(0.3)
        return None

    def extract_window_texts(self, window: Any) -> List[str]:
        if not isinstance(window, dict) or not window.get("process") or not window.get("ax"):
            return []
        proc = window["process"]
        out = self._osascript(
            f'tell application "System Events" to tell process "{proc}" to get name of every window',
            timeout=3.0,
        )
        return [s.strip() for s in (out or "").split(",") if s.strip()]

    def window_contains_any(self, window: Any, keywords: List[str]) -> bool:
        blob = "\n".join(self.extract_window_texts(window)).lower()
        return any(k.lower() in blob for k in keywords)

    def click_control(
        self,
        window: Any,
        names: List[str],
        control_types: Optional[List[str]] = None,
        timeout_sec: float = 6.0,
    ) -> bool:
        if not isinstance(window, dict) or not window.get("process") or not window.get("ax"):
            return False
        proc = window["process"]
        for name in names:
            escaped = name.replace('"', '\\"')
            res = self._osascript(
                f'tell application "System Events" to tell process "{proc}" '
                f'to click (first button of front window whose name contains "{escaped}")',
                timeout=3.0,
            )
            if res is not None:
                return True
        return False

    def set_input_text(
        self,
        window: Any,
        names: List[str],
        text: str,
        timeout_sec: float = 6.0,
    ) -> bool:
        if not isinstance(window, dict) or not window.get("ax"):
            return False
        return self.paste_text(text)

    def set_checkbox(
        self,
        window: Any,
        names: List[str],
        checked: bool,
        timeout_sec: float = 3.0,
    ) -> Optional[bool]:
        return None

    def send_hotkey(self, *keys: str) -> bool:
        if not self.has_accessibility():
            return False
        mods = []
        key_char = ""
        for k in keys:
            lk = k.lower()
            if lk in ("cmd", "command"):
                mods.append("command down")
            elif lk == "ctrl":
                mods.append("control down")
            elif lk == "alt":
                mods.append("option down")
            elif lk == "shift":
                mods.append("shift down")
            else:
                key_char = lk
        if not key_char:
            return False
        using = f" using {{{', '.join(mods)}}}" if mods else ""
        if key_char == "enter":
            script = f'tell application "System Events" to key code 36{using}'
        else:
            script = f'tell application "System Events" to keystroke "{key_char}"{using}'
        return self._osascript(script, timeout=3.0) is not None

    def paste_text(self, text: str) -> bool:
        if not self.set_clipboard(text):
            return False
        time.sleep(0.1)
        return self.send_hotkey("cmd", "v")
