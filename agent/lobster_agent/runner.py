from __future__ import annotations

import platform
import signal
import threading
import time
from typing import Any, Dict, Optional

from . import __version__
from .config import AgentConfig
from .drivers import create_driver
from .evidence import EvidenceArchiver
from .executors import EXECUTORS
from .executors.base import AgentTaskError, TaskContext
from .protocol import ProtocolError, ServerClient
from .safety import ControlState, run_desktop_hud, validate_task_whitelist


class AgentRunner:
    """
    Core lifecycle manager for the Real-Machine Agent:
      - Registers device & capabilities with server
      - Maintains background heartbeat thread (5s) & bidirectional pause/cancel sync
      - Runs long-poll claim loop (<200ms dispatch latency)
      - Executes whitelisted scenario tasks with step-level progress & structured errors
      - Hosts optional always-on-top Desktop HUD on main thread
    """

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self.driver = create_driver()
        self.client = ServerClient(config.server_url, config.token)
        self.control = ControlState()
        self.evidence = EvidenceArchiver(
            base_dir=config.evidence_dir,
            upload_enabled=config.upload_screenshots,
            client=self.client,
        )
        self.installed_apps: Dict[str, Any] = self.driver.detect_apps(config.wemeet_path_override)
        self._heartbeat_thread: Optional[threading.Thread] = None
        self._worker_thread: Optional[threading.Thread] = None
        self.control.set_change_callback(self._sync_pause_immediately)

    def _log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        print(f"[{ts}] [agent:{self.config.device_id}] {msg}", flush=True)

    def _register(self) -> bool:
        try:
            self.installed_apps = self.driver.detect_apps(self.config.wemeet_path_override)
            resp = self.client.register(
                device_id=self.config.device_id,
                name=self.config.device_name,
                platform_name=self.driver.platform_name,
                os_version=platform.version()[:64],
                agent_version=__version__,
                mode=self.config.mode,
                capabilities=list(EXECUTORS.keys()),
                installed_apps=self.installed_apps,
                paused=self.control.local_paused,
            )
            self.control.connected = True
            self.control.apply_server_control(resp.get("control"))
            self._log(
                f"已连接服务端 {self.config.server_url} | 模式={self.config.mode.upper()} | "
                f"浏览器={self.installed_apps.get('browser')} | 腾讯会议={'有' if self.installed_apps.get('wemeet') else '无'}"
            )
            return True
        except ProtocolError as exc:
            self.control.connected = False
            self._log(f"注册失败（稍后重试）: {exc}")
            return False

    def _sync_pause_immediately(self) -> None:
        """Push local HUD pause/resume toggle to server immediately instead of waiting for next heartbeat."""
        def _send() -> None:
            try:
                snap = self.control.snapshot()
                status = "paused" if snap["paused"] else ("busy" if snap["taskId"] else "idle")
                resp = self.client.heartbeat(
                    device_id=self.config.device_id,
                    status=status,
                    local_paused=snap["localPaused"],
                    current_task_id=snap["taskId"],
                    force_sync=True,
                )
                self.control.apply_server_control(resp.get("control"))
            except Exception:
                pass

        threading.Thread(target=_send, daemon=True).start()

    def _heartbeat_loop(self) -> None:
        while not self.control.stop_event.is_set():
            self.control.stop_event.wait(self.config.heartbeat_interval_sec)
            if self.control.stop_event.is_set():
                break
            snap = self.control.snapshot()
            status = "paused" if snap["paused"] else ("busy" if snap["taskId"] else "idle")
            try:
                resp = self.client.heartbeat(
                    device_id=self.config.device_id,
                    status=status,
                    local_paused=snap["localPaused"],
                    current_task_id=snap["taskId"],
                )
                self.control.connected = True
                self.control.apply_server_control(resp.get("control"))
            except ProtocolError as exc:
                if exc.payload.get("needRegister"):
                    self._register()
                else:
                    self.control.connected = False
            except Exception:
                self.control.connected = False

    def execute_task(self, task: Dict[str, Any]) -> None:
        task_id = str(task["id"])
        intent = str(task.get("intent") or "")
        instruction = str(task.get("instruction") or "")
        self._log(f"领单执行 {task_id} | intent={intent} | instruction={instruction!r}")
        self.control.set_task_state(task_id, instruction, "安全白名单校验中…")
        self.evidence.log_event(task_id, {"type": "task_claimed", "intent": intent, "mode": self.config.mode})

        # Defense-in-depth whitelist verification
        ok, err_code, err_msg, err_sug = validate_task_whitelist(task)
        if not ok:
            self._report_failure(
                task_id,
                err_code or "ERR_UNSUPPORTED",
                err_msg or "白名单校验失败",
                err_sug or "请检查指令后重试",
                failed_step_index=0,
            )
            self.control.set_task_state(None, "", "待命中")
            return

        executor = EXECUTORS.get(intent)
        if executor is None:
            self._report_failure(
                task_id,
                "ERR_UNSUPPORTED",
                f"未找到意图 {intent} 对应的执行器",
                "支持播放热门电影，或打开、加入、创建腾讯会议",
                failed_step_index=0,
            )
            self.control.set_task_state(None, "", "待命中")
            return

        # Refresh installed app detection before executing so newly opened/installed apps are noticed
        self.installed_apps = self.driver.detect_apps(self.config.wemeet_path_override)
        ctx = TaskContext(
            task=task,
            config=self.config,
            driver=self.driver,
            client=self.client,
            control=self.control,
            evidence=self.evidence,
            installed_apps=self.installed_apps,
        )

        try:
            result = executor(ctx)
            self.evidence.log_event(task_id, {"type": "task_succeeded", "summary": result.summary, "link": result.link})
            self.client.report_complete(
                task_id=task_id,
                summary=result.summary,
                link=result.link,
                link_text=result.link_text,
                metadata=result.metadata,
                evidence=result.evidence,
            )
            self._log(f"✅ 任务完成 {task_id}: {result.summary}")
        except AgentTaskError as exc:
            self._log(f"⚠️ 任务失败 {task_id} [{exc.code}]: {exc.message}")
            self._report_failure(
                task_id,
                exc.code,
                exc.message,
                exc.suggestion,
                failed_step_index=exc.failed_step_index,
                degraded_to_guide=exc.degraded_to_guide,
                local_screenshot_path=exc.local_screenshot_path,
                evidence=ctx.collected_evidence,
            )
        except Exception as exc:
            self._log(f"❌ 任务未捕获异常 {task_id}: {exc}")
            self._report_failure(
                task_id,
                "ERR_AGENT_EXECUTION",
                f"真机执行发生未预期异常：{exc}",
                "请检查电脑屏幕状态后点击“一键重试”",
                evidence=ctx.collected_evidence,
            )
        finally:
            self.control.set_task_state(None, "", "待命中")

    def _report_failure(
        self,
        task_id: str,
        code: str,
        message: str,
        suggestion: str,
        failed_step_index: Optional[int] = None,
        degraded_to_guide: bool = False,
        local_screenshot_path: Optional[str] = None,
        evidence: Optional[list] = None,
    ) -> None:
        self.evidence.log_event(
            task_id,
            {
                "type": "task_failed",
                "code": code,
                "message": message,
                "degradedToGuide": degraded_to_guide,
                "localScreenshotPath": local_screenshot_path,
            },
        )
        try:
            self.client.report_fail(
                task_id=task_id,
                code=code,
                message=message,
                suggestion=suggestion,
                failed_step_index=failed_step_index,
                degraded_to_guide=degraded_to_guide,
                local_screenshot_path=local_screenshot_path,
                evidence=evidence,
            )
        except Exception as exc:
            self._log(f"上报失败结果异常: {exc}")

    def _worker_loop(self) -> None:
        while not self.control.stop_event.is_set():
            if not self.control.connected:
                if not self._register():
                    self.control.stop_event.wait(3.0)
                    continue

            if self.control.is_paused:
                self.control.stop_event.wait(0.8)
                continue

            try:
                resp = self.client.claim(self.config.device_id, wait_ms=self.config.claim_wait_ms)
                self.control.connected = True
                self.control.apply_server_control(resp.get("control"))
                task = resp.get("task")
                if task:
                    self.execute_task(task)
            except ProtocolError as exc:
                if self.control.stop_event.is_set():
                    break
                if exc.payload.get("needRegister"):
                    self.control.connected = False
                else:
                    self.control.connected = False
                    self._log(f"领单通信异常: {exc}")
                    self.control.stop_event.wait(2.5)
            except Exception as exc:
                if self.control.stop_event.is_set():
                    break
                self.control.connected = False
                self._log(f"领单循环异常: {exc}")
                self.control.stop_event.wait(2.5)

    def start(self) -> None:
        self._log(f"启动龙虾脑实机 Agent v{__version__} | device={self.config.device_id} | mode={self.config.mode}")
        if not self.config.execute:
            self._log("安全提示：当前为 DRY-RUN 预演模式（不会真实操控键鼠）；加 --execute 开启真机操控")
        if not self.config.upload_screenshots:
            self._log(f"隐私保护：诊断截图仅本地保存在 {self.config.evidence_dir}，不上传云端")

        def _handle_sig(_sig: int, _frame: Any) -> None:
            self._log("收到退出信号，正在安全停止…")
            self.stop()

        try:
            signal.signal(signal.SIGINT, _handle_sig)
            signal.signal(signal.SIGTERM, _handle_sig)
        except Exception:
            pass

        self._register()
        self._heartbeat_thread = threading.Thread(target=self._heartbeat_loop, name="agent-heartbeat", daemon=True)
        self._heartbeat_thread.start()

        if self.config.enable_hud:
            self._worker_thread = threading.Thread(target=self._worker_loop, name="agent-worker", daemon=True)
            self._worker_thread.start()
            run_desktop_hud(self.control, self.config.device_id, self.config.mode)
        else:
            try:
                self._worker_loop()
            except KeyboardInterrupt:
                self.stop()

    def stop(self) -> None:
        self.control.stop_event.set()
