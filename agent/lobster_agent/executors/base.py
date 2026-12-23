from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..config import AgentConfig
from ..drivers.base import OSDriver
from ..evidence import EvidenceArchiver
from ..protocol import ServerClient
from ..safety import ControlState


class AgentTaskError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        suggestion: str,
        failed_step_index: Optional[int] = None,
        degraded_to_guide: bool = False,
        local_screenshot_path: Optional[str] = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.suggestion = suggestion
        self.failed_step_index = failed_step_index
        self.degraded_to_guide = degraded_to_guide
        self.local_screenshot_path = local_screenshot_path


@dataclass
class ExecutionResult:
    summary: str
    link: Optional[str] = None
    link_text: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    evidence: List[Dict[str, Any]] = field(default_factory=list)


class TaskContext:
    """Shared execution context passed to every scenario executor."""

    def __init__(
        self,
        task: Dict[str, Any],
        config: AgentConfig,
        driver: OSDriver,
        client: ServerClient,
        control: ControlState,
        evidence: EvidenceArchiver,
        installed_apps: Dict[str, Any],
    ) -> None:
        self.task = task
        self.task_id = str(task["id"])
        self.instruction = str(task.get("instruction") or "")
        self.intent = str(task.get("intent") or "")
        self.params = task.get("params") or {}
        self.config = config
        self.driver = driver
        self.client = client
        self.control = control
        self.evidence = evidence
        self.installed_apps = installed_apps
        self.dry_run = not config.execute
        self.collected_evidence: List[Dict[str, Any]] = []

    def check_interrupts(self, step_index: int) -> None:
        if self.control.is_task_cancelled(self.task_id):
            raise AgentTaskError(
                code="ERR_USER_CANCELLED",
                message="任务在执行过程中被用户中止",
                suggestion="如需继续，请随时点击“一键重试”重新下发",
                failed_step_index=step_index,
            )
        if self.control.is_paused:
            raise AgentTaskError(
                code="ERR_AGENT_PAUSED",
                message="电脑端已触发一键暂停，任务安全中止",
                suggestion="请在电脑浮窗或手机顶部点击「恢复控制」后重试",
                failed_step_index=step_index,
            )

    def run_step(
        self,
        step_index: int,
        name: str,
        start_detail: str,
        fn: Callable[[], Optional[str]],
    ) -> str:
        self.check_interrupts(step_index)
        self.control.set_task_state(self.task_id, self.instruction, name)
        t0 = time.time()
        self.evidence.log_event(self.task_id, {"type": "step_start", "step": step_index, "name": name})
        try:
            resp = self.client.report_progress(self.task_id, step_index, "running", name=name, detail=start_detail)
            if resp.get("cancelled"):
                self.control.cancelled_tasks.add(self.task_id)
                self.check_interrupts(step_index)
            if resp.get("control"):
                self.control.apply_server_control(resp["control"])
        except AgentTaskError:
            raise
        except Exception:
            pass

        self.check_interrupts(step_index)
        try:
            done_detail = fn() or start_detail
            dur_ms = int((time.time() - t0) * 1000)
            self.evidence.log_event(
                self.task_id,
                {"type": "step_done", "step": step_index, "name": name, "durationMs": dur_ms, "detail": done_detail},
            )
            try:
                self.client.report_progress(
                    self.task_id,
                    step_index,
                    "done",
                    name=name,
                    detail=done_detail,
                    duration_ms=dur_ms,
                )
            except Exception:
                pass
            return done_detail
        except AgentTaskError as exc:
            if exc.failed_step_index is None:
                exc.failed_step_index = step_index
            self.evidence.log_event(
                self.task_id,
                {"type": "step_failed", "step": step_index, "name": name, "code": exc.code, "message": exc.message},
            )
            try:
                self.client.report_progress(
                    self.task_id,
                    step_index,
                    "failed",
                    name=name,
                    detail=f"{exc.code}: {exc.message}",
                )
            except Exception:
                pass
            raise
        except Exception as exc:
            err = AgentTaskError(
                code="ERR_AGENT_EXECUTION",
                message=f"步骤「{name}」执行异常：{exc}",
                suggestion="请检查电脑屏幕是否有弹窗阻挡后点击“一键重试”",
                failed_step_index=step_index,
            )
            self.evidence.log_event(
                self.task_id,
                {"type": "step_failed", "step": step_index, "name": name, "code": err.code, "message": str(exc)},
            )
            try:
                self.client.report_progress(self.task_id, step_index, "failed", name=name, detail=str(exc))
            except Exception:
                pass
            raise err from exc

    def record_screenshot(self, stage: str) -> Optional[str]:
        shot = self.evidence.capture_screenshot(self.task_id, stage, dry_run=self.dry_run)
        if shot.get("localPath"):
            self.collected_evidence.append(
                {
                    "stage": stage,
                    "localPath": shot["localPath"],
                    "url": shot.get("remoteUrl"),
                }
            )
        return shot.get("localPath")
