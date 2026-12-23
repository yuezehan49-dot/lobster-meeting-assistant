from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

ALLOWED_INTENTS = frozenset({"movie_play", "meeting_open", "meeting_join", "meeting_create"})
MEETING_CODE_RE = re.compile(r"^\d{3,11}$")


def validate_task_whitelist(task: Dict[str, Any]) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
    """Defense-in-depth validation on Agent side so arbitrary commands can never run."""
    intent = str(task.get("intent") or "")
    params = task.get("params") or {}
    if intent not in ALLOWED_INTENTS:
        return (
            False,
            "ERR_UNSUPPORTED",
            f"Agent 安全白名单拒绝执行未知意图: {intent}",
            "当前真机 Agent 支持播放热门电影，或打开、加入、创建腾讯会议",
        )
    if intent == "meeting_join":
        code = str(params.get("meetingCode") or "").strip()
        if not MEETING_CODE_RE.match(code):
            return (
                False,
                "ERR_MEETING_CODE",
                f"会议码“{code}”未通过 Agent 安全校验（需 3-11 位数字）",
                "请检查会议号后重新下发指令，例如：加入腾讯会议，会议码1234",
            )
    return True, None, None, None


class ControlState:
    """Thread-safe shared control state between AgentRunner, Heartbeat, and Desktop HUD."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.local_paused: bool = False
        self.remote_paused: bool = False
        self.connected: bool = False
        self.current_task_id: Optional[str] = None
        self.current_instruction: str = ""
        self.current_step: str = "待命中"
        self.cancelled_tasks: Set[str] = set()
        self.stop_event = threading.Event()
        self._on_local_change: Optional[Callable[[], None]] = None

    def set_change_callback(self, cb: Callable[[], None]) -> None:
        with self._lock:
            self._on_local_change = cb

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self.local_paused or self.remote_paused

    def toggle_local_pause(self) -> bool:
        cb = None
        with self._lock:
            if self.local_paused or self.remote_paused:
                self.local_paused = False
                self.remote_paused = False
            else:
                self.local_paused = True
            paused = self.local_paused
            cb = self._on_local_change
        if cb:
            try:
                cb()
            except Exception:
                pass
        return paused

    def cancel_current_task(self) -> Optional[str]:
        with self._lock:
            tid = self.current_task_id
            if tid:
                self.cancelled_tasks.add(tid)
            return tid

    def apply_server_control(self, control: Optional[Dict[str, Any]]) -> None:
        if not control:
            return
        with self._lock:
            server_paused = bool(control.get("paused"))
            paused_by = control.get("pausedBy")
            if paused_by == "remote":
                self.remote_paused = server_paused
            elif not server_paused:
                self.remote_paused = False
            for tid in control.get("cancelTaskIds") or []:
                if tid:
                    self.cancelled_tasks.add(str(tid))

    def is_task_cancelled(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self.cancelled_tasks or self.stop_event.is_set()

    def set_task_state(self, task_id: Optional[str], instruction: str = "", step_text: str = "待命中") -> None:
        with self._lock:
            self.current_task_id = task_id
            self.current_instruction = instruction
            self.current_step = step_text

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "connected": self.connected,
                "paused": self.local_paused or self.remote_paused,
                "localPaused": self.local_paused,
                "remotePaused": self.remote_paused,
                "taskId": self.current_task_id,
                "instruction": self.current_instruction,
                "step": self.current_step,
            }


_GUIDE_CARD_SCRIPT = r"""
import json, sys
try:
    import tkinter as tk
except Exception:
    sys.exit(0)

payload = json.loads(sys.argv[1])
root = tk.Tk()
root.title("龙虾脑 · 本地引导卡片")
root.attributes("-topmost", True)
root.configure(bg="#111827")
root.resizable(False, False)

w, h = 420, 260
sw = root.winfo_screenwidth()
root.geometry(f"{w}x{h}+{max(sw - w - 28, 20)}+72")

tk.Label(root, text="🦞 " + payload.get("title", "需要你手动接管"), fg="#f87171", bg="#111827",
         font=("PingFang SC", 13, "bold"), anchor="w").pack(fill="x", padx=16, pady=(14, 4))
tk.Label(root, text=payload.get("message", ""), fg="#e5e7eb", bg="#111827",
         font=("PingFang SC", 10), justify="left", wraplength=384, anchor="w").pack(fill="x", padx=16, pady=(0, 8))

steps = payload.get("steps") or []
if steps:
    box = tk.Frame(root, bg="#1f2937", padx=10, pady=8)
    box.pack(fill="x", padx=16, pady=(0, 10))
    for idx, line in enumerate(steps, 1):
        tk.Label(box, text=f"{idx}. {line}", fg="#cbd5e1", bg="#1f2937",
                 font=("PingFang SC", 10), justify="left", wraplength=360, anchor="w").pack(fill="x", pady=1)

clip = payload.get("clipboard") or ""
btn_row = tk.Frame(root, bg="#111827")
btn_row.pack(fill="x", padx=16, pady=(2, 12))

if clip:
    def copy_again():
        root.clipboard_clear()
        root.clipboard_append(clip)
        btn_copy.config(text="已复制: " + clip[:16])
    btn_copy = tk.Button(btn_row, text="复制关键信息", command=copy_again,
                         bg="#2563eb", fg="white", relief="flat", padx=10, pady=4)
    btn_copy.pack(side="left")

tk.Button(btn_row, text="知道了（关闭）", command=root.destroy,
          bg="#374151", fg="white", relief="flat", padx=12, pady=4).pack(side="right")

root.after(45000, root.destroy)
root.mainloop()
"""


def show_degraded_guide_card(
    title: str,
    message: str,
    steps: List[str],
    clipboard_text: Optional[str] = None,
    enabled: bool = True,
) -> bool:
    """Pop up a non-blocking local Guide Card on desktop when automation degrades (PRD §8.1)."""
    if not enabled:
        return False
    payload = json.dumps(
        {"title": title, "message": message, "steps": steps, "clipboard": clipboard_text or ""},
        ensure_ascii=False,
    )
    try:
        subprocess.Popen(
            [sys.executable, "-c", _GUIDE_CARD_SCRIPT, payload],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def run_desktop_hud(control: ControlState, device_id: str, mode: str) -> None:
    """
    Always-visible compact floating HUD on main thread (works safely on both Windows & macOS).
    Fulfills PRD §8.2: user always sees when PC is being controlled and can pause/abort in 1 click.
    """
    try:
        import tkinter as tk
    except Exception:
        # Headless fallback: wait until stop_event
        while not control.stop_event.is_set():
            control.stop_event.wait(0.5)
        return

    try:
        root = tk.Tk()
    except Exception:
        while not control.stop_event.is_set():
            control.stop_event.wait(0.5)
        return

    root.title("龙虾脑 · 实机控制浮窗")
    root.attributes("-topmost", True)
    root.configure(bg="#0f172a")
    root.resizable(False, False)

    w, h = 320, 148
    sw = root.winfo_screenwidth()
    root.geometry(f"{w}x{h}+{max(sw - w - 20, 20)}+24")

    header = tk.Frame(root, bg="#0f172a")
    header.pack(fill="x", padx=12, pady=(10, 4))
    title_lbl = tk.Label(
        header,
        text=f"🦞 龙虾脑 · {device_id}",
        fg="#f8fafc",
        bg="#0f172a",
        font=("PingFang SC", 11, "bold"),
    )
    title_lbl.pack(side="left")
    mode_lbl = tk.Label(
        header,
        text="真机执行" if mode == "execute" else "DRY-RUN",
        fg="#34d399" if mode == "execute" else "#fbbf24",
        bg="#1e293b",
        font=("PingFang SC", 9, "bold"),
        padx=6,
        pady=2,
    )
    mode_lbl.pack(side="right")

    status_lbl = tk.Label(root, text="状态：连接中…", fg="#94a3b8", bg="#0f172a", font=("PingFang SC", 10), anchor="w")
    status_lbl.pack(fill="x", padx=12)

    step_lbl = tk.Label(
        root,
        text="待命中",
        fg="#cbd5e1",
        bg="#1e293b",
        font=("PingFang SC", 9),
        anchor="w",
        padx=8,
        pady=5,
        wraplength=286,
        justify="left",
    )
    step_lbl.pack(fill="x", padx=12, pady=(6, 8))

    btn_row = tk.Frame(root, bg="#0f172a")
    btn_row.pack(fill="x", padx=12, pady=(0, 8))

    def on_pause() -> None:
        control.toggle_local_pause()

    def on_abort() -> None:
        control.cancel_current_task()

    pause_btn = tk.Button(
        btn_row,
        text="⏸ 一键暂停",
        command=on_pause,
        bg="#d97706",
        fg="white",
        relief="flat",
        padx=10,
        pady=3,
        font=("PingFang SC", 9, "bold"),
    )
    pause_btn.pack(side="left")

    abort_btn = tk.Button(
        btn_row,
        text="🛑 中止当前任务",
        command=on_abort,
        bg="#dc2626",
        fg="white",
        relief="flat",
        padx=10,
        pady=3,
        font=("PingFang SC", 9, "bold"),
    )
    abort_btn.pack(side="right")

    def on_close() -> None:
        control.stop_event.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)

    def refresh() -> None:
        if control.stop_event.is_set():
            try:
                root.destroy()
            except Exception:
                pass
            return
        snap = control.snapshot()
        if snap["paused"]:
            status_lbl.config(text="状态：⏸ 已暂停远程接管", fg="#fbbf24")
            pause_btn.config(text="▶ 恢复接管", bg="#16a34a")
        elif not snap["connected"]:
            status_lbl.config(text="状态：重连服务端中…", fg="#f87171")
            pause_btn.config(text="⏸ 一键暂停", bg="#d97706")
        elif snap["taskId"]:
            status_lbl.config(text=f"状态：⚡ 正在操控电脑 ({snap['taskId']})", fg="#38bdf8")
            pause_btn.config(text="⏸ 一键暂停", bg="#d97706")
        else:
            status_lbl.config(text="状态：● 在线守护 · 待命中", fg="#34d399")
            pause_btn.config(text="⏸ 一键暂停", bg="#d97706")

        step_text = snap["step"] or "待命中"
        if snap["instruction"]:
            step_text = f"指令：{snap['instruction'][:22]}\n进度：{step_text[:34]}"
        step_lbl.config(text=step_text)
        abort_btn.config(state="normal" if snap["taskId"] else "disabled")
        root.after(300, refresh)

    root.after(200, refresh)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        control.stop_event.set()
