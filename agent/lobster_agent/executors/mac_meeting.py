"""Tencent Meeting on a Mac with the app-specific 龙虾脑会议助手 grant."""
from __future__ import annotations

import re
import time

from ..drivers.meeting_helper import HelperError, personal_room_number, save_personal_room
from .base import AgentTaskError, ExecutionResult, TaskContext
from .meeting_open import launch_meeting_window

DEFAULTS = "在腾讯会议菜单选择「偏好设置 → 常规设置」，取消勾选「入会开启麦克风」和「入会开启摄像头」，保留设置窗口再试。"
VERIFY = "请在电脑上核对会议状态和音视频开关，避免重复提交。"
ERRORS = {
    "ERR_INTERRUPTED": ("本次会议请求未通过最后确认，已停止。", "请核对任务是否已取消或过期。"),
    "ERR_WINDOW": ("客户端有其他窗口或未准备就绪。", "请保留腾讯会议首页和常规设置，关闭多余弹窗后重试。"),
    "ERR_HELPER": ("会议助手未能完成检查。", VERIFY),
    "ERR_ACCESSIBILITY": ("会议助手未获腾讯会议控制权限。", "请在「系统设置 → 隐私与安全 → 系统与 App 保护覆盖」中只允许龙虾脑会议助手控制腾讯会议。"),
    "ERR_DEFAULTS": ("无法确认入会默认关麦和关摄像头。", DEFAULTS),
    "ERR_LOGIN_REQUIRED": ("腾讯会议尚未登录。", "请先在电脑上登录。"),
    "ERR_IN_MEETING": ("检测到已有会议，已停止操作。", VERIFY),
    "ERR_MEETING_BUSY": ("腾讯会议正在使用中，本次未提交。", "请先查看电脑上的会议窗口或提示框。"),
    "ERR_FORM_CHANGED": ("已有入会表单内容、音视频开关未关闭或窗口发生变化。", "请保留空白的入会表单并关闭麦克风和摄像头。"),
    "ERR_MEDIA": ("无法确认音视频开关均已关闭。", DEFAULTS),
    "ERR_FOCUS": ("腾讯会议窗口失去焦点。", VERIFY),
    "ERR_INVITE": ("检测到会中状态，未能核实完整邀请。", "请在电脑上查看会议信息，勿重复建会。"),
    "ERR_PERSONAL_ROOM": ("未设置个人会议号，本次未入会。", "点「快速会议」后，在 Mac 上输入你自己的 10 位个人会议号。"),
    "ERR_ENTRY_CONTROL": ("当前客户端无法直接创建随机会议。", "请使用控制页的「快速会议」进入个人会议室。"),
    "ERR_MEETING_CODE": ("请提供完整的 9 至 11 位会议号。", "请使用邀请中的实际会议号。"),
}
FEEDBACK = {
    "invalid": "会议号无效。", "ended": "会议已结束或过期。", "locked": "会议已锁定或人数已满。",
    "password": "请在腾讯会议客户端输入会议密码。", "waiting": "正在等待主持人允许入会。",
    "notStarted": "会议尚未开始。", "connection": "腾讯会议网络连接异常。",
}


def inspect_client(helper) -> dict:
    state = helper.check()
    if state.get("trusted") is not True:
        raise HelperError("ERR_ACCESSIBILITY")
    ui = state.get("ui")
    if not state.get("running") or not ui or not ui.get("windows"):
        raise HelperError("ERR_WINDOW")
    if ui.get("login"):
        raise HelperError("ERR_LOGIN_REQUIRED")
    if ui.get("active") is not False:
        raise HelperError("ERR_IN_MEETING")
    return ui


def route_for(ui: dict, joining: bool) -> str:
    if ui.get("joinForm") or ui.get("field"):
        if joining and ui.get("joinForm", {}).get("readyForInput") is True:
            return "form"
        raise HelperError("ERR_FORM_CHANGED")
    if ui.get("canJoin" if joining else "canCreate"):
        return "native"
    defaults = ui.get("entryDefaults") or {}
    if defaults.get("micOn") is not False or defaults.get("cameraOn") is not False:
        raise HelperError("ERR_DEFAULTS")
    if not joining:
        raise HelperError("ERR_ENTRY_CONTROL")
    if not ui.get("assistReady") or not ui.get("directAvailable"):
        raise HelperError("ERR_WINDOW")
    return "direct"


def execute_mac_meeting(ctx: TaskContext) -> ExecutionResult:
    helper = ctx.driver.meeting_helper
    configure = ctx.instruction == "设置个人会议号后发起快速会议"
    personal = ctx.intent == "meeting_create" and (configure or ctx.instruction == "发起快速会议")
    joining = ctx.intent == "meeting_join" or personal
    code = str(ctx.params.get("meetingCode", "")).strip() if ctx.intent == "meeting_join" else ""
    route = ""
    submitted = False

    def check_available(ui):
        if ui.get("active"):
            raise HelperError("ERR_IN_MEETING")
        if ctx.driver.meeting_activity() is True:
            raise HelperError("ERR_MEETING_BUSY")

    def preflight():
        nonlocal code
        state = helper.check() if helper else {}
        if state.get("trusted") is not True:
            raise HelperError("ERR_ACCESSIBILITY")
        if not ctx.task.get("meetingConfirmed"):
            raise AgentTaskError("ERR_CONFIRMATION", "未收到本次会议的确认。", "请刷新控制页并确认本次操作。")
        if personal:
            if ctx.params:
                raise HelperError("ERR_INTERRUPTED")
            check_available(state.get("ui") or {})
            if not configure:
                try:
                    code = personal_room_number()
                except HelperError:
                    pass
            if not code:
                confirm_task(0)
                code = ctx.driver.request_personal_room(lambda: confirm_task(0))
                confirm_task(0)
                save_personal_room(code)
        elif joining and not re.fullmatch(r"[0-9]{9,11}", code):
            raise HelperError("ERR_MEETING_CODE")
        return "会议助手已获腾讯会议控制权限"

    def activate():
        ui = helper.check().get("ui", {})
        check_available(ui)
        # An existing form must stay focused. The helper can raise the exact form.
        if not ui.get("joinForm") and not ui.get("canCreate") and launch_meeting_window(ctx) is None:
            raise HelperError("ERR_WINDOW")
        return "已定位腾讯会议客户端"

    def prepare():
        nonlocal route
        ui = inspect_client(helper)
        if not ui.get("entryDefaults") and not any(ui.get(k) for k in ("canJoin", "canCreate", "field", "joinForm")):
            ctx.driver.launch_uri("wemeet://page/setting")
            for _ in range(5):
                ctx.check_interrupts(2)
                time.sleep(0.25)
                ui = inspect_client(helper)
                if ui.get("entryDefaults"):
                    break
        route = route_for(ui, joining)
        return {"direct": "已核对入会默认值，准备使用会议号直达",
                "form": "已确认空白表单可填写且麦克风和摄像头均关闭",
                "native": "已识别客户端控件，提交前将复核音视频开关"}[route]

    def confirm_task(index=3):
        ctx.check_interrupts(index)
        detail = "请在 Mac 上填写个人会议号，只需设置一次" if index == 0 else "复核本次确认和暂停状态"
        reply = ctx.client.report_progress(ctx.task_id, index, "running", detail=detail)
        ctx.control.apply_server_control(reply.get("control"))
        ctx.check_interrupts(index)
        current = reply.get("task") or {}
        if (reply.get("cancelled") or current.get("status") != "executing"
                or current.get("id") != ctx.task_id or current.get("intent") != ctx.intent
                or (personal and current.get("instruction") != ctx.instruction)
                or not current.get("meetingConfirmed") or current.get("params") != ctx.params):
            raise HelperError("ERR_INTERRUPTED")

    def permit(submit: bool):
        nonlocal submitted
        ctx.check_interrupts(3)
        if submit:
            if submitted:
                raise HelperError("ERR_UNCERTAIN")
            confirm_task()
            if ctx.driver.meeting_activity() is True:
                raise HelperError("ERR_MEETING_BUSY")
            ctx.check_interrupts(3)
            submitted = True

    def invoke():
        if route_for(inspect_client(helper), joining) != route:
            raise HelperError("ERR_FORM_CHANGED")
        # Use the same verified in-app join path. Keep the room number off the server.
        reply = helper.execute("meeting_join" if personal else ctx.intent, code, permit, route)
        if not submitted:
            raise HelperError("ERR_INTERRUPTED")
        result.update(reply.get("result") or {})
        if not result:
            hint = "请查看腾讯会议的提示。若显示「会议不存在」，请核对头像下的个人会议号。" if personal else VERIFY
            raise AgentTaskError("ERR_MEETING_CONFIRM_REQUIRED", FEEDBACK.get(reply.get("joinFeedback"), "客户端未确认入会。"), hint)
        return "客户端已返回会议状态"

    def verify():
        if result.get("muted") is not True or result.get("cameraOff") is not True:
            raise HelperError("ERR_UNCERTAIN")
        if joining:
            if result.get("joined") is not True or (route == "direct" and result.get("targetVerified") is not True):
                raise HelperError("ERR_UNCERTAIN")
            if personal:
                return "已进入个人会议室，麦克风和摄像头均已关闭"
            return "已核实入会，麦克风和摄像头均已关闭"
        if (result.get("created") is not True or not re.fullmatch(r"[0-9]{9,11}", result.get("number") or "")
                or not re.fullmatch(r"https://meeting\.tencent\.com/(?:dm|s)/[A-Za-z0-9_-]{1,200}", result.get("link") or "")):
            raise HelperError("ERR_INVITE")
        return "已核实会议号、邀请链接和音视频状态"

    result = {}

    def step(index, title, fn):
        def guarded():
            try:
                return fn()
            except HelperError as exc:
                error = str(exc)
                message, hint = ERRORS.get(error, ("无法核实客户端状态。", VERIFY))
                raise AgentTaskError("ERR_MEETING_CONFIRM_REQUIRED" if submitted else error, message, hint) from exc
        return ctx.run_step(index, title, title, guarded)

    step(0, "检查会议助手和本次确认", preflight)
    step(1, "定位腾讯会议", activate)
    step(2, "检查会议入口和音视频设置", prepare)
    step(3, "提交入会请求" if ctx.intent == "meeting_join" else "请求快速会议", invoke)
    summary = step(4, "核实会中状态", verify)
    if personal:
        return ExecutionResult(summary=summary, metadata={"inMeeting": True, "muted": True, "cameraOff": True})
    return ExecutionResult(
        summary=summary if joining else f"已创建腾讯会议，会议号 {result['number']}，麦克风和摄像头均已关闭",
        link=None if joining else result["link"], link_text=None if joining else "查看会议邀请",
        metadata={"meetingCode": code if joining else result["number"], "muted": True, "cameraOff": True},
    )
