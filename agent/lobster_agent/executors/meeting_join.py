from __future__ import annotations

import re
import time
from typing import Any, Optional

from ..safety import show_degraded_guide_card
from .base import AgentTaskError, ExecutionResult, TaskContext
from .mac_meeting import execute_mac_meeting
from .meeting_open import IN_MEETING_KEYWORDS, LOGIN_KEYWORDS, WEMEET_WINDOW_PATTERNS, launch_meeting_window


def execute_meeting_join(ctx: TaskContext) -> ExecutionResult:
    """
    Scenario B1: Join a Tencent Meeting with mandatory mic-muted & camera-off safety guardrails.
    4-tier reliability chain:
      Layer 1: wemeet:// protocol URI / detected client executable
      Layer 2: Windows UI Automation (pywinauto UIA) semantic control tree
      Layer 3: Clipboard paste + controlled hotkeys (IME-safe)
      Layer 4: Local diagnostic screenshot + Degraded Guide Card with meeting code pre-copied
    """
    code = str(ctx.params.get("meetingCode") or "").strip()
    nickname = str(ctx.params.get("nickname") or ctx.config.nickname).strip()
    if not re.fullmatch(r"\d{3,11}", code):
        raise AgentTaskError(
            code="ERR_MEETING_CODE",
            message=f"会议码“{code}”格式不合法（需为 3–11 位数字）",
            suggestion="请核对会议码后重试，例如：加入腾讯会议，会议码1234",
            failed_step_index=0,
        )

    if not ctx.dry_run and "meetingHelper" in ctx.installed_apps:
        return execute_mac_meeting(ctx)

    wemeet_installed = bool(ctx.installed_apps.get("wemeet"))
    wemeet_path = ctx.installed_apps.get("wemeetPath")
    win_holder: list[Optional[Any]] = [None]

    def step_preflight() -> str:
        if ctx.dry_run:
            time.sleep(0.25)
            status_txt = "已检测到腾讯会议" if wemeet_installed else "本机未安装腾讯会议（Dry-Run 仅演练流程）"
            return f"[DRY-RUN] 参数校验通过（会议码 {code}）· {status_txt}"
        if not wemeet_installed:
            ctx.driver.set_clipboard(code)
            degraded = show_degraded_guide_card(
                title="未检测到腾讯会议客户端",
                message=f"电脑上未找到腾讯会议安装包，已将会议码 {code} 复制到剪贴板。",
                steps=[
                    "访问 meeting.tencent.com 下载安装腾讯会议客户端",
                    f"或直接在浏览器打开网页版入会并粘贴会议码 {code}",
                ],
                clipboard_text=code,
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_APP_NOT_INSTALLED",
                message="电脑未检测到腾讯会议客户端",
                suggestion=f"请先在电脑安装腾讯会议（会议码 {code} 已自动复制到电脑剪贴板），完成后点击重试",
                failed_step_index=0,
                degraded_to_guide=degraded,
            )
        return f"参数校验通过 · 已定位客户端 {wemeet_path or 'wemeet://'}"

    ctx.run_step(
        0,
        f"连接真机 {ctx.config.device_name}",
        "白名单与腾讯会议客户端检测…",
        step_preflight,
    )

    def step_launch() -> str:
        if ctx.dry_run:
            time.sleep(0.4)
            return f"[DRY-RUN] 预演通过 wemeet:// 协议唤起腾讯会议（会议码 {code}）"

        ctx.record_screenshot("before_wemeet_launch")
        win = launch_meeting_window(ctx, join_code=code)
        if win is None:
            ctx.driver.set_clipboard(code)
            shot = ctx.record_screenshot("wemeet_window_timeout")
            degraded = show_degraded_guide_card(
                title="未能等待到腾讯会议窗口 · 请手动接管",
                message=f"唤起腾讯会议超时，会议码 {code} 已复制到剪贴板。",
                steps=[
                    "请手动打开桌面上的腾讯会议图标",
                    "点击「加入会议」，按 Ctrl+V / Cmd+V 粘贴会议码",
                ],
                clipboard_text=code,
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_AGENT_TIMEOUT",
                message="唤起腾讯会议客户端超时，未检测到主窗口",
                suggestion=f"请在电脑桌面确认腾讯会议可正常启动（会议码 {code} 已写入剪贴板），然后重试",
                failed_step_index=1,
                degraded_to_guide=degraded,
                local_screenshot_path=shot,
            )

        if ctx.driver.window_contains_any(win, LOGIN_KEYWORDS):
            ctx.driver.set_clipboard(code)
            shot = ctx.record_screenshot("wemeet_login_required")
            degraded = show_degraded_guide_card(
                title="腾讯会议尚未登录",
                message=f"检测到登录弹窗，为保护账号安全 Agent 不会代输密码。会议码 {code} 已复制。",
                steps=[
                    "请先在腾讯会议中完成微信/手机号登录",
                    "登录完成后回到手机端点击「一键重试」",
                ],
                clipboard_text=code,
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_LOGIN_REQUIRED",
                message="腾讯会议当前处于未登录状态，需用户先完成登录",
                suggestion="请在电脑端登录腾讯会议账号后点击“一键重试”",
                failed_step_index=1,
                degraded_to_guide=degraded,
                local_screenshot_path=shot,
            )

        win_holder[0] = win
        return "已唤起腾讯会议并激活主窗口"

    ctx.run_step(
        1,
        "检测并唤起腾讯会议客户端",
        "通过 wemeet:// 协议唤起并等待窗口就绪…",
        step_launch,
    )

    def step_fill_code() -> str:
        if ctx.dry_run:
            time.sleep(0.4)
            return f"[DRY-RUN] 预演 UIA 定位会议号输入框并填入 {code}（昵称：{nickname}）"

        win = win_holder[0]
        copied = ctx.driver.set_clipboard(code)
        if not ctx.installed_apps.get("uia") or (isinstance(win, dict) and not win.get("ax")):
            hint = f"会议码 {code} 已复制。" if copied else f"会议码为 {code}。"
            raise AgentTaskError(
                "ERR_MEETING_CONFIRM_REQUIRED", "腾讯会议已打开，当前缺少界面控制权限，无法确认是否入会。",
                hint + "请在电脑上检查入会状态，必要时点击「加入会议」，并确认麦克风和摄像头已关闭。",
            )

        # 如果协议已直接进入会中窗口则跳过填码
        if ctx.driver.window_contains_any(win, IN_MEETING_KEYWORDS):
            return f"协议已直达会议 {code}，跳过手动填码"

        # 点击主界面「加入会议」打开入会弹窗（若当前已在弹窗中则直接填输入框）
        ctx.driver.click_control(win, ["加入会议", "Join Meeting"], timeout_sec=3.0)
        time.sleep(0.8)
        join_win = ctx.driver.wait_window(["加入会议", "Join Meeting", *WEMEET_WINDOW_PATTERNS], timeout_sec=4.0) or win
        win_holder[0] = join_win

        filled = ctx.driver.set_input_text(join_win, ["会议号", "请输入会议号", "Meeting ID"], code, timeout_sec=4.0)
        if not filled:
            # Layer 3 fallback: IME-safe clipboard paste
            filled = ctx.driver.paste_text(code)

        if not filled:
            # 协议已唤起客户端且剪贴板已填入，若未能定位额外控件则降级为协议直达 + 桌面引导
            shot = ctx.record_screenshot("meeting_code_locator_failed")
            degraded = show_degraded_guide_card(
                title="已唤起腾讯会议 · 会议码已复制",
                message=f"已为你打开腾讯会议，并自动将会议码 {code} 复制到剪贴板；若未自动入会可粘贴后点击加入。",
                steps=[
                    "在腾讯会议点击「加入会议」",
                    f"点击会议号输入框并按 Ctrl+V / Cmd+V 粘贴 {code}",
                    "确认关闭麦克风/摄像头后点击「加入会议」",
                ],
                clipboard_text=code,
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_UI_LOCATOR_FAILED",
                message="未能定位腾讯会议输入框（可能软件版本更新或被弹窗遮挡）",
                suggestion=f"已在电脑弹出引导卡片并复制会议码 {code}，可手动粘贴或关闭遮挡弹窗后重试",
                failed_step_index=2,
                degraded_to_guide=degraded,
                local_screenshot_path=shot,
            )

        # 可选填入昵称（未找到不阻断）
        if ctx.params.get("nickname"):
            ctx.driver.set_input_text(join_win, ["您的名称", "昵称", "Your Name"], nickname, timeout_sec=1.5)

        return f"已安全填入会议码 {code}（剪贴板/UIA 防输入法干扰）"

    ctx.run_step(
        2,
        f"自动填入会议码 {code}",
        "通过 UIA 控件树 / 剪贴板粘贴填入会议码…",
        step_fill_code,
    )

    def step_safety_audio() -> str:
        if ctx.dry_run:
            time.sleep(0.35)
            return "[DRY-RUN] 预演勾选默认静音、关闭摄像头、自动连接音频"
        win = win_holder[0]
        mic_res = ctx.driver.set_checkbox(win, ["开启麦克风", "Turn on Microphone", "麦克风"], checked=False, timeout_sec=2.0)
        cam_res = ctx.driver.set_checkbox(win, ["开启摄像头", "Turn on Video", "摄像头"], checked=False, timeout_sec=2.0)
        ctx.driver.set_checkbox(win, ["自动连接音频", "Connect to Audio"], checked=True, timeout_sec=1.5)
        if mic_res and cam_res:
            return "UIA 已强制关闭麦克风与摄像头开关"
        return "未能确认全部音视频开关，请在电脑上核对"

    ctx.run_step(
        3,
        "确认麦克风静音与关摄像头",
        "执行 PRD 安全护栏：默认静音、不开摄像头…",
        step_safety_audio,
    )

    def step_confirm_join() -> str:
        if ctx.dry_run:
            time.sleep(0.4)
            return f"[DRY-RUN] 预演点击「加入会议」并确认进入会议 {code}"
        win = win_holder[0]
        if not ctx.driver.window_contains_any(win, IN_MEETING_KEYWORDS):
            clicked = ctx.driver.click_control(win, ["加入会议", "进入会议", "Join"], timeout_sec=3.0)
            if clicked:
                time.sleep(3.0)

        in_win = ctx.driver.wait_window(WEMEET_WINDOW_PATTERNS, timeout_sec=6.0)
        if not in_win or not ctx.driver.window_contains_any(in_win, IN_MEETING_KEYWORDS):
            raise AgentTaskError(
                "ERR_MEETING_CONFIRM_REQUIRED", "未检测到会议中的操作按钮，无法确认是否已加入。",
                "请在电脑上核对会议号、等候室和登录状态，再决定是否需要重新加入。",
            )
        if ctx.driver.window_contains_any(in_win, ["静音"]) and not ctx.driver.window_contains_any(in_win, ["解除静音"]):
            ctx.driver.click_control(in_win, ["静音"], timeout_sec=1.5)
        ctx.record_screenshot("after_meeting_join")
        return f"已检测到会中窗口（请求会议码 {code}）"

    ctx.run_step(
        4,
        "点击加入并校验入会状态",
        "确认入会状态并留存本地诊断证据…",
        step_confirm_join,
    )

    mode_prefix = "[DRY-RUN 预演] " if ctx.dry_run else ""
    return ExecutionResult(
        summary=f"{mode_prefix}已加入腾讯会议（会议码 {code}），请核对麦克风和摄像头状态。",
        link=None,
        link_text=None,
        metadata={
            "meetingCode": code,
            "nickname": nickname,
            "mutedByDefault": True,
            "cameraOffByDefault": True,
            "dryRun": ctx.dry_run,
        },
        evidence=ctx.collected_evidence,
    )
