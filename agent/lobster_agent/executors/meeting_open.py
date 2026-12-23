from __future__ import annotations

import subprocess
from typing import Any, Optional

from .base import AgentTaskError, ExecutionResult, TaskContext

WEMEET_WINDOW_PATTERNS = ["腾讯会议", "TencentMeeting", "Tencent Meeting", "WeMeet", "VooV"]
LOGIN_KEYWORDS = ["微信登录", "手机号登录", "密码登录", "扫码登录", "Sign in", "Log in"]
# “共享屏幕” and “邀请” also appear on the home screen.
IN_MEETING_KEYWORDS = ["离开会议", "结束会议", "解除静音", "Leave Meeting", "End Meeting", "Unmute"]


def launch_meeting_window(ctx: TaskContext, join_code: Optional[str] = None) -> Optional[Any]:
    """Open the installed app or route a join request once. Verify the actual window."""
    path = ctx.installed_apps.get("wemeetPath")
    uri = f"wemeet://page/inmeeting?meeting_code={join_code}" if join_code else "wemeet://page/home"
    # Reopening the macOS bundle alone can raise an old schedule dialog
    # while the main window stays in the Dock. Target home explicitly.
    attempts = [("uri", uri)]
    if path:
        app_first = not join_code and not str(path).endswith(".app")
        attempts.insert(0 if app_first else 1, ("app", str(path)))

    launched = False
    for kind, target in attempts:
        ctx.check_interrupts(1)
        try:
            if kind == "app":
                ctx.driver.launch_executable(target)
            else:
                ctx.driver.launch_uri(target)
        except (OSError, subprocess.SubprocessError):
            continue
        launched = True
        win = ctx.driver.wait_window(WEMEET_WINDOW_PATTERNS, timeout_sec=8.0)
        if win is not None:
            return win

    if not launched:
        raise AgentTaskError(
            "ERR_APP_LAUNCH_FAILED", "系统无法启动腾讯会议",
            "请检查客户端安装位置，或用 --wemeet-path 指定应用路径。", failed_step_index=1,
        )
    return None


def execute_meeting_open(ctx: TaskContext) -> ExecutionResult:
    def preflight() -> str:
        if ctx.dry_run:
            return "[DRY-RUN] 仅预演打开客户端"
        if not ctx.installed_apps.get("wemeet"):
            raise AgentTaskError(
                "ERR_APP_NOT_INSTALLED", "电脑未检测到腾讯会议客户端",
                "请先安装腾讯会议，或用 --wemeet-path 指定应用路径。",
            )
        return "已检测到腾讯会议客户端"

    def launch() -> str:
        if ctx.dry_run:
            return "[DRY-RUN] 未实际打开应用"
        if launch_meeting_window(ctx) is None:
            raise AgentTaskError(
                "ERR_AGENT_TIMEOUT", "未检测到腾讯会议的前台窗口",
                "请检查电脑是否锁屏、窗口是否被最小化或其他应用遮挡，然后重试。",
            )
        return "已确认腾讯会议窗口在前台显示"

    ctx.run_step(0, f"连接真机 {ctx.config.device_name}", "检测腾讯会议客户端", preflight)
    summary = ctx.run_step(1, "打开腾讯会议", "启动客户端并检查前台窗口", launch)
    return ExecutionResult(summary=summary, metadata={"dryRun": ctx.dry_run})
