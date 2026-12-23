from __future__ import annotations

import os
import platform
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


def default_device_id() -> str:
    host = socket.gethostname().split(".")[0] or "PC"
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in host).upper()
    prefix = "WIN" if platform.system() == "Windows" else ("MAC" if platform.system() == "Darwin" else "LNX")
    if safe.startswith(prefix):
        return safe[:28]
    return f"{prefix}-{safe}"[:28]


@dataclass
class AgentConfig:
    server_url: str = "http://localhost:3399"
    device_id: str = field(default_factory=default_device_id)
    device_name: str = ""
    token: str = ""
    execute: bool = False  # False = safe dry-run default; True = real OS control
    enable_hud: bool = True
    enable_guide_card: bool = True
    upload_screenshots: bool = False  # PRD §8.2: privacy-by-default (local archive only)
    use_playwright: bool = True
    browser_preference: str = "edge"  # edge | chrome | default
    nickname: str = "龙虾脑用户"
    heartbeat_interval_sec: float = 5.0
    claim_wait_ms: int = 15000
    step_timeout_sec: float = 35.0
    evidence_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent / "evidence")
    wemeet_path_override: Optional[str] = None

    def __post_init__(self) -> None:
        self.server_url = self.server_url.rstrip("/")
        if not self.device_name:
            os_tag = platform.system()
            self.device_name = f"{self.device_id} ({os_tag})"
        if not self.token:
            self.token = os.environ.get("AGENT_TOKEN", "").strip()
        self.evidence_dir = Path(self.evidence_dir)

    @property
    def mode(self) -> str:
        return "execute" if self.execute else "dry-run"
