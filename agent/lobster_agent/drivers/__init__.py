from __future__ import annotations

import platform

from .base import OSDriver
from .macos import MacOSDriver
from .windows import WindowsDriver


def create_driver() -> OSDriver:
    sys_name = platform.system()
    if sys_name == "Windows":
        return WindowsDriver()
    if sys_name == "Darwin":
        return MacOSDriver()
    # Fallback to WindowsDriver interface for generic Linux dry-run/CI environments
    return WindowsDriver()
