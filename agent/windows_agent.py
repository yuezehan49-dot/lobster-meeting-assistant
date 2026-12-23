#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
龙虾脑 · 实机 Agent 启动入口 (v0.2)
====================================

兼容原启动方式，内部委托给模块化 `lobster_agent` 引擎：
  - 环境体检：python3 agent/windows_agent.py --doctor
  - 安全预演：python3 agent/windows_agent.py --server http://<服务端IP>:3399
  - 真机执行：python3 agent/windows_agent.py --server http://<服务端IP>:3399 --execute
"""

import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from lobster_agent.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
