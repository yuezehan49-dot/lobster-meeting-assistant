from __future__ import annotations

import re
import time
from typing import Any, Optional, Tuple

from ..safety import show_degraded_guide_card
from .base import AgentTaskError, ExecutionResult, TaskContext
from .mac_meeting import execute_mac_meeting
from .meeting_open import IN_MEETING_KEYWORDS, LOGIN_KEYWORDS, WEMEET_WINDOW_PATTERNS, launch_meeting_window

INVITE_URL_RE = re.compile(r"https?://meeting\.tencent\.com/[^\s\u4e00-\u9fa5]+", re.I)
MEETING_ID_RE = re.compile(r"(?:会议号|腾讯会议|Meeting ID)\s*[:：]?\s*([\d\s-]{9,15})")


def _parse_invite_text(text: str) -> Tuple[Optional[str], Optional[str]]:
    url_match = INVITE_URL_RE.search(text or "")
    code_match = MEETING_ID_RE.search(text or "")
    code = re.sub(r"[\s-]+", "", code_match.group(1)) if code_match else None
    if not code:
        digits = re.search(r"\b(\d{3}[-\s]?\d{3}[-\s]?\d{3,5})\b", text or "")
        if digits:
            code = re.sub(r"[\s-]+", "", digits.group(1))
    return code, (url_match.group(0) if url_match else None)


def execute_meeting_create(ctx: TaskContext) -> ExecutionResult:
    """
    Scenario B2: Create a Tencent Meeting (Quick Meeting) and return REAL meeting ID & invite URL.
    """
    if not ctx.dry_run and "meetingHelper" in ctx.installed_apps:
        return execute_mac_meeting(ctx)

    wemeet_installed = bool(ctx.installed_apps.get("wemeet"))
    wemeet_path = ctx.installed_apps.get("wemeetPath")
    win_holder: list[Optional[Any]] = [None]
    extracted: dict[str, Optional[str]] = {"code": None, "link": None}

    def step_preflight() -> str:
        if ctx.dry_run:
            time.sleep(0.25)
            return f"[DRY-RUN] 白名单校验通过 · 腾讯会议检测：{'已安装' if wemeet_installed else '未安装（预演模式）'}"
        if not wemeet_installed:
            degraded = show_degraded_guide_card(
                title="未检测到腾讯会议客户端",
                message="电脑上未找到腾讯会议客户端，无法自动创建快速会议。",
                steps=[
                    "访问 meeting.tencent.com 下载安装腾讯会议客户端并登录",
                    "安装完成后回到手机端点击「一键重试」",
                ],
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_APP_NOT_INSTALLED",
                message="电脑未检测到腾讯会议客户端",
                suggestion="请先在电脑安装并登录腾讯会议，完成后点击“一键重试”",
                failed_step_index=0,
                degraded_to_guide=degraded,
            )
        return f"已定位腾讯会议客户端：{wemeet_path or 'wemeet://'}"

    ctx.run_step(
        0,
        f"连接真机 {ctx.config.device_name}",
        "白名单与客户端环境探测…",
        step_preflight,
    )

    def step_launch() -> str:
        if ctx.dry_run:
            time.sleep(0.35)
            return "[DRY-RUN] 预演唤起腾讯会议主窗口"
        ctx.record_screenshot("before_meeting_create")
        win = launch_meeting_window(ctx)
        if win is None:
            shot = ctx.record_screenshot("create_window_timeout")
            degraded = show_degraded_guide_card(
                title="未能等待到腾讯会议主窗口",
                message="自动唤起腾讯会议超时，请手动点击桌面腾讯会议图标创建快速会议。",
                steps=["打开腾讯会议主界面", "点击「快速会议」→「进入会议」"],
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_AGENT_TIMEOUT",
                message="唤起腾讯会议客户端超时",
                suggestion="请确认电脑上的腾讯会议可正常打开后重试",
                failed_step_index=1,
                degraded_to_guide=degraded,
                local_screenshot_path=shot,
            )
        if ctx.driver.window_contains_any(win, LOGIN_KEYWORDS):
            shot = ctx.record_screenshot("create_login_required")
            degraded = show_degraded_guide_card(
                title="腾讯会议尚未登录",
                message="检测到登录页，请先登录腾讯会议后再发起快速会议。",
                steps=["在电脑端完成腾讯会议登录", "回到手机端点击「一键重试」"],
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_LOGIN_REQUIRED",
                message="腾讯会议未登录，无法自动创建会议",
                suggestion="请先在电脑登录腾讯会议账号后点击“一键重试”",
                failed_step_index=1,
                degraded_to_guide=degraded,
                local_screenshot_path=shot,
            )
        win_holder[0] = win
        return "已唤起并前置腾讯会议主窗口"

    ctx.run_step(
        1,
        "检测并唤起腾讯会议客户端",
        "唤起客户端并检查登录态…",
        step_launch,
    )

    def step_quick_meeting() -> str:
        if ctx.dry_run:
            time.sleep(0.4)
            return "[DRY-RUN] 预演点击「快速会议」并关闭麦克风与摄像头"
        win = win_holder[0]
        if not ctx.installed_apps.get("uia") or (isinstance(win, dict) and not win.get("ax")):
            raise AgentTaskError(
                "ERR_MEETING_CONFIRM_REQUIRED", "腾讯会议已打开，当前缺少界面控制权限，尚未创建会议。",
                "请在电脑上点击「快速会议」，确认麦克风和摄像头已关闭，再进入会议。",
            )
        clicked = ctx.driver.click_control(win, ["快速会议", "Quick Meeting"], timeout_sec=5.0)
        if not clicked:
            shot = ctx.record_screenshot("quick_meeting_btn_missing")
            degraded = show_degraded_guide_card(
                title="未找到「快速会议」按钮 · 请手动接管",
                message="腾讯会议界面可能被弹窗遮挡或版本已更新，已降级为桌面引导。",
                steps=["在腾讯会议主界面点击「快速会议」", "关闭麦克风和摄像头后点击「进入会议」"],
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_UI_LOCATOR_FAILED",
                message="未能定位「快速会议」控件（可能被弹窗遮挡或界面更新）",
                suggestion="请关闭电脑上的弹窗后重试，或按电脑屏幕引导卡片手动建会",
                failed_step_index=2,
                degraded_to_guide=degraded,
                local_screenshot_path=shot,
            )
        time.sleep(0.9)
        sub_win = ctx.driver.wait_window(["快速会议", "Quick Meeting", *WEMEET_WINDOW_PATTERNS], timeout_sec=4.0) or win
        ctx.driver.set_checkbox(sub_win, ["开启麦克风", "麦克风"], checked=False, timeout_sec=1.5)
        ctx.driver.set_checkbox(sub_win, ["开启摄像头", "摄像头"], checked=False, timeout_sec=1.5)
        entered = ctx.driver.click_control(sub_win, ["进入会议", "开始会议", "Enter"], timeout_sec=3.0)
        if entered:
            time.sleep(3.0)
        in_win = ctx.driver.wait_window(WEMEET_WINDOW_PATTERNS, timeout_sec=6.0)
        if not in_win or not ctx.driver.window_contains_any(in_win, IN_MEETING_KEYWORDS):
            raise AgentTaskError(
                "ERR_MEETING_CONFIRM_REQUIRED", "未检测到会议中的操作按钮，无法确认是否已创建会议。",
                "请在电脑端核对会议状态。如仍在预览页，请确认麦克风和摄像头已关闭后再进入会议。",
            )
        win_holder[0] = in_win
        return "已检测到会中窗口"

    ctx.run_step(
        2,
        "点击“快速会议”并配置静音",
        "UIA 定位快速会议 · 强制默认静音…",
        step_quick_meeting,
    )

    def step_extract_invite() -> str:
        if ctx.dry_run:
            time.sleep(0.35)
            extracted["code"] = "886002233"
            extracted["link"] = "https://meeting.tencent.com/dm/dry-run-preview"
            return "[DRY-RUN] 预演读取会议号与邀请链接"

        in_win = win_holder[0]
        texts = "\n".join(ctx.driver.extract_window_texts(in_win))
        code, link = _parse_invite_text(texts)

        if not code or not link:
            # Do not mistake a pre-existing clipboard value for a new invitation.
            before = ctx.driver.get_clipboard()
            copy_actions = ["复制邀请", "复制会议信息", "复制全部信息"]
            copied = ctx.driver.click_control(in_win, copy_actions, timeout_sec=2.0)
            if not copied and ctx.driver.click_control(in_win, ["邀请"], timeout_sec=1.0):
                copied = ctx.driver.click_control(in_win, copy_actions, timeout_sec=2.0)
            if copied:
                time.sleep(0.5)
                clip_text = ctx.driver.get_clipboard()
                if clip_text != before:
                    c2, l2 = _parse_invite_text(clip_text)
                    code = code or c2
                    link = link or l2

        extracted["code"] = code
        extracted["link"] = link
        ctx.record_screenshot("after_meeting_create")
        if code:
            return f"已提取真实会议号 {code}" + (" 及邀请链接" if link else "")
        return "会议已创建（未能自动解析剪贴板邀请，请在电脑端点击「邀请」复制）"

    ctx.run_step(
        3,
        "提取会议号与邀请链接",
        "读取会中信息 / 剪贴板解析真实会议号…",
        step_extract_invite,
    )

    ctx.run_step(
        4,
        "回传执行结果",
        "同步会议信息到手机端…",
        lambda: (time.sleep(0.15), "结果已封装完毕")[1],
    )

    mode_prefix = "[DRY-RUN 预演] " if ctx.dry_run else ""
    code_str = extracted["code"]
    if code_str:
        summary = f"{mode_prefix}腾讯会议已创建：会议号 {code_str}"
    else:
        summary = f"{mode_prefix}已检测到会中窗口，请在电脑上查看会议号并核对音视频状态。"

    return ExecutionResult(
        summary=summary,
        link=extracted["link"],
        link_text="打开会议邀请链接" if extracted["link"] else None,
        metadata={
            "meetingCode": code_str,
            "inviteLink": extracted["link"],
            "dryRun": ctx.dry_run,
        },
        evidence=ctx.collected_evidence,
    )
