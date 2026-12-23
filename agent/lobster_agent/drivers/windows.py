from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import OSDriver


def _module_available(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


class WindowsDriver(OSDriver):
    """
    Production Windows 10/11 automation driver.
    Strategy:
      1. Windows Registry + filesystem probing for Edge / Chrome / Tencent Meeting
      2. UI Automation via pywinauto (backend='uia') for semantic control tree access
      3. IME-safe text entry via UIA ValuePattern or PowerShell/pyperclip clipboard paste
      4. Controlled hotkey fallback (PyAutoGUI with FAILSAFE=True / pywinauto keyboard)
    """

    platform_name = "Windows"

    def __init__(self) -> None:
        self.platform_name = f"Windows {platform.release()}"

    def _find_wemeet_exe(self, override: Optional[str] = None) -> Optional[str]:
        if override and Path(override).exists():
            return str(Path(override))

        # 1. Check Windows Registry protocol handler for wemeet://
        try:
            import winreg  # type: ignore

            for hive, subkey in [
                (winreg.HKEY_CLASSES_ROOT, r"wemeet\shell\open\command"),
                (winreg.HKEY_CURRENT_USER, r"Software\Classes\wemeet\shell\open\command"),
            ]:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        val, _ = winreg.QueryValueEx(key, "")
                        m = re.search(r'"([^"]+\.exe)"|([^\s"]+\.exe)', str(val), re.I)
                        if m:
                            cand = m.group(1) or m.group(2)
                            if cand and Path(cand).exists():
                                return cand
                except OSError:
                    continue
        except Exception:
            pass

        # 2. Check standard install directories
        roots = [
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_candidates = [
            r"Tencent\WeMeet\wemeetapp.exe",
            r"Tencent\WeMeet\WeMeetApp.exe",
            r"WeMeet\wemeetapp.exe",
        ]
        for root in roots:
            if not root:
                continue
            for rel in rel_candidates:
                p = Path(root) / rel
                if p.exists():
                    return str(p)
        return None

    def _find_browser(self, preference: str = "edge") -> Optional[str]:
        edge_paths = [
            shutil.which("msedge"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ]
        chrome_paths = [
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
        ]
        ordered = edge_paths + chrome_paths if preference == "edge" else chrome_paths + edge_paths
        for p in ordered:
            if p and Path(p).exists():
                return str(p)
        return None

    def detect_apps(self, wemeet_override: Optional[str] = None) -> Dict[str, Any]:
        browser = self._find_browser("edge")
        wemeet_exe = self._find_wemeet_exe(wemeet_override)
        return {
            "browser": Path(browser).name if browser else "default",
            "browserPath": browser,
            "wemeet": bool(wemeet_exe),
            "wemeetPath": wemeet_exe,
            "uia": _module_available("pywinauto") or _module_available("uiautomation"),
            "pywinauto": _module_available("pywinauto"),
            "playwright": _module_available("playwright"),
            "pyautogui": _module_available("pyautogui"),
            "pillow": _module_available("PIL"),
        }

    def open_url(self, url: str, browser_preference: str = "edge") -> str:
        browser = self._find_browser(browser_preference)
        if browser:
            subprocess.Popen([browser, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return Path(browser).name
        if hasattr(os, "startfile"):
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["cmd", "/c", "start", "", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "系统默认浏览器"

    def launch_uri(self, uri: str) -> None:
        if hasattr(os, "startfile"):
            os.startfile(uri)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["cmd", "/c", "start", "", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def launch_executable(self, exe_path: str, args: Optional[List[str]] = None) -> None:
        subprocess.Popen([exe_path, *(args or [])], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def set_clipboard(self, text: str) -> bool:
        try:
            import pyperclip  # type: ignore

            pyperclip.copy(text)
            return True
        except Exception:
            pass
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
            return res.returncode == 0
        except Exception:
            return False

    def get_clipboard(self) -> str:
        try:
            import pyperclip  # type: ignore

            return str(pyperclip.paste() or "")
        except Exception:
            pass
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                capture_output=True,
                timeout=4,
            )
            if res.returncode == 0:
                return res.stdout.decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        return ""

    def wait_window(self, title_patterns: List[str], timeout_sec: float = 10.0) -> Optional[Any]:
        try:
            from pywinauto import Desktop  # type: ignore
        except Exception:
            return None

        deadline = time.time() + timeout_sec
        compiled = [re.compile(pat, re.I) for pat in title_patterns]
        while time.time() < deadline:
            try:
                for win in Desktop(backend="uia").windows():
                    title = ""
                    try:
                        title = win.window_text() or ""
                    except Exception:
                        continue
                    if any(r.search(title) for r in compiled):
                        try:
                            win.set_focus()
                        except Exception:
                            pass
                        return win
            except Exception:
                pass
            time.sleep(0.4)
        return None

    def _iter_descendants(self, window: Any) -> List[Any]:
        if window is None:
            return []
        try:
            return list(window.descendants())
        except Exception:
            return []

    def extract_window_texts(self, window: Any) -> List[str]:
        texts: List[str] = []
        for ctrl in self._iter_descendants(window):
            try:
                t = (ctrl.window_text() or "").strip()
                if t:
                    texts.append(t)
            except Exception:
                continue
        return texts

    def window_contains_any(self, window: Any, keywords: List[str]) -> bool:
        texts = self.extract_window_texts(window)
        blob = "\n".join(texts).lower()
        return any(k.lower() in blob for k in keywords)

    def _find_control(
        self,
        window: Any,
        names: List[str],
        control_types: Optional[List[str]] = None,
        timeout_sec: float = 5.0,
    ) -> Optional[Any]:
        if window is None:
            return None
        allowed_types = {t.lower() for t in (control_types or [])}
        lower_names = [n.lower() for n in names]
        deadline = time.time() + timeout_sec

        while time.time() < deadline:
            for ctrl in self._iter_descendants(window):
                try:
                    info = ctrl.element_info
                    ctype = str(getattr(info, "control_type", "") or "").lower()
                    if allowed_types and ctype not in allowed_types:
                        continue
                    cname = str(getattr(info, "name", "") or ctrl.window_text() or "").strip().lower()
                    if not cname:
                        continue
                    if any(n == cname or n in cname for n in lower_names):
                        return ctrl
                except Exception:
                    continue
            time.sleep(0.35)
        return None

    def click_control(
        self,
        window: Any,
        names: List[str],
        control_types: Optional[List[str]] = None,
        timeout_sec: float = 6.0,
    ) -> bool:
        ctrl = self._find_control(window, names, control_types or ["Button", "Text", "MenuItem", "ListItem"], timeout_sec)
        if ctrl is None:
            return False
        try:
            ctrl.invoke()
            return True
        except Exception:
            pass
        try:
            ctrl.click_input()
            return True
        except Exception:
            return False

    def set_input_text(
        self,
        window: Any,
        names: List[str],
        text: str,
        timeout_sec: float = 6.0,
    ) -> bool:
        ctrl = self._find_control(window, names, ["Edit", "ComboBox"], timeout_sec)
        if ctrl is None:
            return False
        try:
            ctrl.set_focus()
        except Exception:
            pass
        try:
            ctrl.set_edit_text(text)
            return True
        except Exception:
            pass
        try:
            ctrl.click_input()
            time.sleep(0.15)
            self.send_hotkey("ctrl", "a")
            return self.paste_text(text)
        except Exception:
            return False

    def set_checkbox(
        self,
        window: Any,
        names: List[str],
        checked: bool,
        timeout_sec: float = 3.0,
    ) -> Optional[bool]:
        ctrl = self._find_control(window, names, ["CheckBox", "Button"], timeout_sec)
        if ctrl is None:
            return None
        try:
            state = ctrl.get_toggle_state()  # 1 = checked, 0 = unchecked
            is_checked = bool(state)
            if is_checked != checked:
                ctrl.toggle()
            return True
        except Exception:
            return None

    def send_hotkey(self, *keys: str) -> bool:
        try:
            import pyautogui  # type: ignore

            pyautogui.FAILSAFE = True
            pyautogui.hotkey(*keys)
            return True
        except Exception:
            pass
        try:
            from pywinauto.keyboard import send_keys  # type: ignore

            mod_map = {"ctrl": "^", "alt": "%", "shift": "+"}
            seq = ""
            for k in keys:
                lk = k.lower()
                if lk in mod_map:
                    seq += mod_map[lk]
                elif lk == "enter":
                    seq += "{ENTER}"
                else:
                    seq += lk
            send_keys(seq)
            return True
        except Exception:
            return False

    def paste_text(self, text: str) -> bool:
        if not self.set_clipboard(text):
            return False
        time.sleep(0.1)
        return self.send_hotkey("ctrl", "v")
