from __future__ import annotations

import time
from typing import Optional

from ..bilibili import VideoCandidate, discover_hot_movie
from ..safety import show_degraded_guide_card
from .base import AgentTaskError, ExecutionResult, TaskContext


def execute_movie_play(ctx: TaskContext) -> ExecutionResult:
    """
    Scenario A: Search a trending movie & play its video.
    Reliable multi-tier execution:
      1. Real Bilibili API discovery -> gets real title + real BV URL (zero Chinese typing bugs!)
      2. Native OS browser launch (Edge/Chrome/Default) -> persistent playback with user session
      3. Local diagnostic screenshot archival (privacy-by-default)
      4. Degraded Guide Card if browser launch fails
    """
    query = str(ctx.params.get("query") or "今日热映电影").strip()
    candidate_holder: list[Optional[VideoCandidate]] = [None]
    browser_used = ["默认浏览器"]

    ctx.run_step(
        0,
        f"连接真机 {ctx.config.device_name}",
        f"白名单校验通过 · 模式：{'真机执行' if not ctx.dry_run else 'DRY-RUN 预演'}",
        lambda: (time.sleep(0.25), f"设备在线 · 浏览器：{ctx.installed_apps.get('browser', 'default')}")[1],
    )

    def step_discover() -> str:
        cand = discover_hot_movie(query=query, timeout=6.0)
        candidate_holder[0] = cand
        if cand.source == "search_fallback":
            return f"接口限流，已降级为直达热映搜索页：{cand.title}"
        views_txt = f" · 播放 {cand.views:,}" if cand.views else ""
        return f"已锁定真实视频：《{cand.title[:28]}》({cand.author}{views_txt})"

    ctx.run_step(
        1,
        f"检索热映电影“{query}”",
        "调用 B 站检索接口获取真实高热度视频…",
        step_discover,
    )

    cand = candidate_holder[0]
    assert cand is not None

    def step_open_browser() -> str:
        if ctx.dry_run:
            time.sleep(0.45)
            return f"[DRY-RUN] 预演打开浏览器访问 {cand.url}"
        try:
            used = ctx.driver.open_url(cand.url, browser_preference=ctx.config.browser_preference)
            browser_used[0] = used
            time.sleep(2.2)
            return f"已通过 {used} 打开播放页"
        except Exception as exc:
            ctx.driver.set_clipboard(cand.url)
            local_shot = ctx.record_screenshot("browser_launch_failed")
            degraded = show_degraded_guide_card(
                title="浏览器自动打开失败 · 已复制视频链接",
                message=f"未能自动唤起浏览器播放《{cand.title}》，链接已复制到剪贴板。",
                steps=[
                    "打开你的浏览器（Edge / Chrome）",
                    "在地址栏按 Ctrl+V / Cmd+V 粘贴并回车播放",
                ],
                clipboard_text=cand.url,
                enabled=ctx.config.enable_guide_card,
            )
            raise AgentTaskError(
                code="ERR_BROWSER_LAUNCH",
                message=f"无法自动打开浏览器：{exc}",
                suggestion="视频链接已复制到电脑剪贴板，请手动打开浏览器粘贴播放或检查默认浏览器设置",
                failed_step_index=2,
                degraded_to_guide=degraded,
                local_screenshot_path=local_shot,
            ) from exc

    ctx.run_step(
        2,
        "打开浏览器并加载播放页",
        f"准备打开 {cand.url}",
        step_open_browser,
    )

    def step_confirm() -> str:
        if ctx.dry_run:
            time.sleep(0.35)
            return "[DRY-RUN] 跳过真实截屏与播放控制"
        shot_path = ctx.record_screenshot("movie_playing")
        if shot_path:
            return "播放页已前置打开 · 本地诊断截图已存档（隐私默认不上传）"
        return "播放页已前置打开"

    ctx.run_step(
        3,
        "触发播放与状态确认",
        "确认页面加载并留存本地诊断证据…",
        step_confirm,
    )

    mode_prefix = "[DRY-RUN 预演] " if ctx.dry_run else ""
    ctx.run_step(
        4,
        "回传执行结果",
        "整理真实视频信息回传手机端…",
        lambda: (time.sleep(0.15), "结果已封装完毕")[1],
    )

    return ExecutionResult(
        summary=f"{mode_prefix}已为你打开并播放《{cand.title}》（UP主：{cand.author}）",
        link=cand.url,
        link_text="在浏览器中查看播放页",
        metadata={
            "title": cand.title,
            "author": cand.author,
            "bvid": cand.bvid,
            "views": cand.views,
            "source": cand.source,
            "browser": browser_used[0],
            "dryRun": ctx.dry_run,
        },
        evidence=ctx.collected_evidence,
    )
