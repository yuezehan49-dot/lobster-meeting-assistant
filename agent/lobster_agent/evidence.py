from __future__ import annotations

import base64
import json
import platform
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .protocol import ServerClient


class EvidenceArchiver:
    """
    Local-first diagnostic evidence archiver (PRD §8.1 + §8.2).
    - Always saves audit logs & optional screenshots locally under agent/evidence/<task_id>/.
    - Never uploads screenshots to server unless user explicitly opts in via --upload-screenshots.
    """

    def __init__(self, base_dir: Path, upload_enabled: bool = False, client: Optional[ServerClient] = None) -> None:
        self.base_dir = Path(base_dir)
        self.upload_enabled = upload_enabled
        self.client = client

    def task_dir(self, task_id: str) -> Path:
        safe_id = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in task_id)
        d = self.base_dir / safe_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def log_event(self, task_id: str, event: Dict[str, Any]) -> None:
        try:
            fp = self.task_dir(task_id) / "audit.jsonl"
            record = {"ts": int(time.time() * 1000), **event}
            with fp.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def capture_screenshot(self, task_id: str, stage: str, dry_run: bool = False) -> Dict[str, Optional[str]]:
        """Capture screenshot locally; upload only if upload_enabled is True."""
        if dry_run:
            return {"localPath": None, "remoteUrl": None}

        safe_stage = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in stage)
        out_path = self.task_dir(task_id) / f"{int(time.time())}-{safe_stage}.png"
        ok = self._take_screenshot(out_path)
        if not ok or not out_path.exists():
            return {"localPath": None, "remoteUrl": None}

        remote_url: Optional[str] = None
        if self.upload_enabled and self.client is not None:
            try:
                raw = out_path.read_bytes()
                if len(raw) <= 3_500_000:
                    b64 = base64.b64encode(raw).decode("ascii")
                    resp = self.client.upload_screenshot(task_id, safe_stage, b64)
                    remote_url = resp.get("url")
            except Exception:
                remote_url = None

        self.log_event(task_id, {"type": "screenshot", "stage": safe_stage, "localPath": str(out_path), "uploaded": bool(remote_url)})
        return {"localPath": str(out_path), "remoteUrl": remote_url}

    @staticmethod
    def _take_screenshot(out_path: Path) -> bool:
        # 1. Pillow ImageGrab (Windows / macOS)
        try:
            from PIL import ImageGrab  # type: ignore

            img = ImageGrab.grab()
            img.save(str(out_path), "PNG")
            return True
        except Exception:
            pass

        # 2. macOS built-in screencapture (zero deps)
        if platform.system() == "Darwin":
            try:
                res = subprocess.run(
                    ["screencapture", "-x", str(out_path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return res.returncode == 0 and out_path.exists()
            except Exception:
                pass

        # 3. Windows zero-dep PowerShell screenshot fallback
        if platform.system() == "Windows":
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "Add-Type -AssemblyName System.Drawing; "
                "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
                "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
                "$g = [System.Drawing.Graphics]::FromImage($bmp); "
                "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
                f"$bmp.Save('{str(out_path).replace(chr(39), chr(39)*2)}', [System.Drawing.Imaging.ImageFormat]::Png); "
                "$g.Dispose(); $bmp.Dispose()"
            )
            try:
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                )
                return res.returncode == 0 and out_path.exists()
            except Exception:
                pass

        # 4. PyAutoGUI fallback
        try:
            import pyautogui  # type: ignore

            pyautogui.screenshot(str(out_path))
            return out_path.exists()
        except Exception:
            return False
