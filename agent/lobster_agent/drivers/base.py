from __future__ import annotations

import abc
from typing import Any, Dict, List, Optional


class OSDriver(abc.ABC):
    """Abstract OS automation driver (Windows UIA / macOS AppleScript / DryRun)."""

    platform_name: str = "Unknown"

    @abc.abstractmethod
    def detect_apps(self, wemeet_override: Optional[str] = None) -> Dict[str, Any]:
        """Detect installed browser, Tencent Meeting, and automation backends."""

    @abc.abstractmethod
    def open_url(self, url: str, browser_preference: str = "edge") -> str:
        """Open URL in browser and return description of the browser used."""

    @abc.abstractmethod
    def launch_uri(self, uri: str) -> None:
        """Launch a custom protocol URI such as wemeet://..."""

    @abc.abstractmethod
    def launch_executable(self, exe_path: str, args: Optional[List[str]] = None) -> None:
        """Launch a local executable."""

    @abc.abstractmethod
    def set_clipboard(self, text: str) -> bool:
        """Write UTF-8 text (including Chinese) into system clipboard."""

    @abc.abstractmethod
    def get_clipboard(self) -> str:
        """Read UTF-8 text from system clipboard."""

    @abc.abstractmethod
    def wait_window(self, title_patterns: List[str], timeout_sec: float = 10.0) -> Optional[Any]:
        """Wait until a matching desktop window appears and return its handle/wrapper."""

    @abc.abstractmethod
    def window_contains_any(self, window: Any, keywords: List[str]) -> bool:
        """Return True if the window's UI tree contains any of the given text keywords."""

    @abc.abstractmethod
    def click_control(
        self,
        window: Any,
        names: List[str],
        control_types: Optional[List[str]] = None,
        timeout_sec: float = 6.0,
    ) -> bool:
        """Locate a semantic UI control by name/type and click it."""

    @abc.abstractmethod
    def set_input_text(
        self,
        window: Any,
        names: List[str],
        text: str,
        timeout_sec: float = 6.0,
    ) -> bool:
        """Locate an Edit input control and set its value (IME-safe via UIA or clipboard)."""

    @abc.abstractmethod
    def set_checkbox(
        self,
        window: Any,
        names: List[str],
        checked: bool,
        timeout_sec: float = 3.0,
    ) -> Optional[bool]:
        """Ensure checkbox matches `checked`. Returns True/False if changed/verified, None if not found."""

    @abc.abstractmethod
    def send_hotkey(self, *keys: str) -> bool:
        """Send a controlled keyboard shortcut (e.g. 'alt', 'a')."""

    @abc.abstractmethod
    def paste_text(self, text: str) -> bool:
        """Copy text to clipboard and paste into active input (safe for Chinese & IME)."""

    @abc.abstractmethod
    def extract_window_texts(self, window: Any) -> List[str]:
        """Extract visible text nodes from window for verification / meeting info extraction."""
