from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from . import __version__
from .config import AgentConfig, default_device_id
from .doctor import run_doctor
from .runner import AgentRunner


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="windows_agent.py",
        description="龙虾脑 (Lobster Brain) v0.2 实机 Agent — 将手机端自然语言任务变为可靠的桌面执行",
    )
    ap.add_argument("--server", default="http://localhost:3399", help="龙虾脑服务端地址 (默认 http://localhost:3399)")
    ap.add_argument("--device-id", default=default_device_id(), help="设备唯一标识 (默认按主机名生成)")
    ap.add_argument("--name", default="", help="设备展示名称 (手机端与看板可见)")
    ap.add_argument("--token", default="", help="Agent 鉴权令牌 (也可用环境变量 AGENT_TOKEN)")
    ap.add_argument("--execute", action="store_true", help="开启真机操控模式 (默认安全 DRY-RUN 预演)")
    ap.add_argument("--no-hud", action="store_true", help="关闭桌面常驻控制浮窗 (适合无界面/自动化测试)")
    ap.add_argument("--no-guide-card", action="store_true", help="关闭失败时弹出的本地引导卡片")
    ap.add_argument(
        "--upload-screenshots",
        action="store_true",
        help="允许将诊断截图上传至服务端用于看板排查 (默认关闭，仅存本机以保护隐私)",
    )
    ap.add_argument("--browser", default="edge", choices=["edge", "chrome", "safari", "default"], help="首选浏览器")
    ap.add_argument("--nickname", default="龙虾脑用户", help="加入腾讯会议的默认昵称")
    ap.add_argument("--wemeet-path", default=None, help="手动指定腾讯会议客户端可执行文件路径")
    ap.add_argument("--doctor", action="store_true", help="运行本机环境自检并输出诊断报告后退出")
    ap.add_argument("--json", action="store_true", help="与 --doctor 配合输出 JSON 报告")
    ap.add_argument("--version", action="version", version=f"Lobster Brain Agent v{__version__}")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)

    config = AgentConfig(
        server_url=args.server,
        device_id=args.device_id,
        device_name=args.name,
        token=args.token,
        execute=bool(args.execute),
        enable_hud=not args.no_hud,
        enable_guide_card=not args.no_guide_card,
        upload_screenshots=bool(args.upload_screenshots),
        browser_preference=args.browser,
        nickname=args.nickname,
        wemeet_path_override=args.wemeet_path,
    )

    if args.doctor:
        return run_doctor(config, as_json=bool(args.json))

    runner = AgentRunner(config)
    runner.start()
    return 0


if __name__ == "__main__":
    sys.exit(main())
