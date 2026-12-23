from __future__ import annotations

import json
import platform
import sys
from typing import Any, Dict, List

from . import __version__
from .config import AgentConfig
from .drivers import create_driver
from .protocol import ProtocolError, ServerClient


def run_doctor(config: AgentConfig, as_json: bool = False) -> int:
    driver = create_driver()
    apps = driver.detect_apps(config.wemeet_path_override)

    tk_ok = False
    try:
        import tkinter  # noqa: F401

        tk_ok = True
    except Exception:
        tk_ok = False

    server_ok = False
    server_msg = ""
    auth_required = False
    client = ServerClient(config.server_url, config.token)
    try:
        health = client.health()
        server_ok = bool(health.get("ok"))
        auth_required = bool(health.get("authRequired"))
        server_msg = f"在线 (v{health.get('version', '?')})"
    except ProtocolError as exc:
        server_msg = str(exc)

    recommendations: List[str] = []
    if not server_ok:
        recommendations.append(f"请先启动服务端：node server.js（当前目标 {config.server_url} 不可达）")
    if auth_required and not config.token:
        recommendations.append("服务端已开启 AGENT_TOKEN 鉴权，启动 Agent 时请传入 --token <TOKEN>")
    if platform.system() == "Windows" and not apps.get("pywinauto"):
        recommendations.append("Windows 推荐安装控件树引擎：pip install -r agent/requirements-windows.txt")
    if not apps.get("wemeet"):
        recommendations.append("未检测到腾讯会议客户端（如需执行入会/建会，请安装腾讯会议或用 --wemeet-path 指定路径）")

    report: Dict[str, Any] = {
        "agentVersion": __version__,
        "deviceId": config.device_id,
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": sys.version.split()[0],
        "server": {"url": config.server_url, "ok": server_ok, "detail": server_msg, "authRequired": auth_required},
        "apps": apps,
        "hudAvailable": tk_ok,
        "privacy": {
            "uploadScreenshots": config.upload_screenshots,
            "evidenceDir": str(config.evidence_dir),
        },
        "recommendations": recommendations,
    }

    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if server_ok else 1

    print("")
    print(f"🦞 龙虾脑实机 Agent 体检报告 (v{__version__})")
    print("=" * 56)
    print(f"  设备标识   : {config.device_id} ({config.device_name})")
    print(f"  操作系统   : {report['os']} | Python {report['python']}")
    print(f"  服务端连通 : {'✅ ' + server_msg if server_ok else '❌ ' + server_msg} ({config.server_url})")
    print(f"  浏览器探测 : {'✅ ' + str(apps.get('browser')) if apps.get('browser') else '⚠️ 仅系统默认'}")
    print(f"  腾讯会议   : {'✅ 已安装 (' + str(apps.get('wemeetPath')) + ')' if apps.get('wemeet') else '⚠️ 未检测到'}")
    print(f"  控件树 UIA : {'✅ 就绪' if apps.get('uia') else '⚠️ 未安装 pywinauto（将降级剪贴板+引导卡）'}")
    print(f"  桌面 HUD   : {'✅ Tkinter 可用' if tk_ok else '⚠️ 不可用（将以无界面模式运行）'}")
    print(f"  隐私模式   : {'⚠️ 允许上传诊断截图' if config.upload_screenshots else '✅ 默认仅本地留存，不上传屏幕画面'}")
    if recommendations:
        print("\n建议处理项：")
        for idx, rec in enumerate(recommendations, 1):
            print(f"  {idx}. {rec}")
    else:
        print("\n✅ 环境全部就绪！可运行以下命令启动真机模式：")
        print(f"   python3 agent/windows_agent.py --server {config.server_url} --execute")
    print("")
    return 0 if server_ok else 1
