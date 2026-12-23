from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional


class ProtocolError(RuntimeError):
    def __init__(self, message: str, status_code: Optional[int] = None, payload: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload or {}


class ServerClient:
    """Zero-dependency HTTP/JSON client for the Lobster Brain v0.2 Agent protocol."""

    def __init__(self, server_url: str, token: str = "") -> None:
        self.server_url = server_url.rstrip("/")
        self.token = token.strip()
        # 始终绕过系统代理（如 Clash/VPN 7897），避免切换代理时导致本地/局域网连接被拒绝
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": "LobsterBrain-Agent/0.2.0",
        }
        if self.token:
            headers["X-Agent-Token"] = self.token
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        timeout: float = 10.0,
        retries: int = 2,
    ) -> Dict[str, Any]:
        url = f"{self.server_url}{path}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        last_err: Optional[Exception] = None
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
            try:
                with self._opener.open(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                try:
                    payload = json.loads(raw) if raw else {}
                except Exception:
                    payload = {"message": raw}
                raise ProtocolError(
                    payload.get("message") or (payload.get("error") or {}).get("message") or f"HTTP {exc.code}",
                    status_code=exc.code,
                    payload=payload,
                ) from exc
            except (urllib.error.URLError, OSError) as exc:
                last_err = exc
                if attempt < retries:
                    time.sleep(0.35 * (attempt + 1))
                    continue
                reason = getattr(exc, "reason", exc)
                raise ProtocolError(f"无法连接服务端 {url}: {reason}") from exc
        raise ProtocolError(f"无法连接服务端 {url}: {last_err}")

    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/api/health", timeout=5.0)

    def register(
        self,
        device_id: str,
        name: str,
        platform_name: str,
        os_version: str,
        agent_version: str,
        mode: str,
        capabilities: List[str],
        installed_apps: Dict[str, Any],
        paused: bool = False,
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/agent/register",
            {
                "deviceId": device_id,
                "name": name,
                "platform": platform_name,
                "osVersion": os_version,
                "agentVersion": agent_version,
                "mode": mode,
                "capabilities": capabilities,
                "installedApps": installed_apps,
                "paused": paused,
            },
            timeout=8.0,
        )

    def heartbeat(
        self,
        device_id: str,
        status: str,
        local_paused: bool,
        current_task_id: Optional[str],
        installed_apps: Optional[Dict[str, Any]] = None,
        force_sync: bool = False,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "deviceId": device_id,
            "status": status,
            "localPaused": local_paused,
            "currentTaskId": current_task_id,
            "forceSync": force_sync,
        }
        if installed_apps is not None:
            payload["installedApps"] = installed_apps
        return self._request("POST", "/api/agent/heartbeat", payload, timeout=8.0)

    def claim(self, device_id: str, wait_ms: int = 15000) -> Dict[str, Any]:
        timeout = max(wait_ms / 1000.0 + 6.0, 10.0)
        return self._request(
            "POST",
            "/api/agent/claim",
            {"deviceId": device_id, "waitMs": wait_ms},
            timeout=timeout,
        )

    def report_progress(
        self,
        task_id: str,
        step_index: int,
        status: str,
        name: Optional[str] = None,
        detail: Optional[str] = None,
        duration_ms: Optional[int] = None,
        screenshot_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"stepIndex": step_index, "status": status}
        if name is not None:
            body["name"] = name
        if detail is not None:
            body["detail"] = detail
        if duration_ms is not None:
            body["durationMs"] = duration_ms
        if screenshot_url is not None:
            body["screenshotUrl"] = screenshot_url
        return self._request("POST", f"/api/agent/tasks/{task_id}/progress", body, timeout=8.0)

    def report_steps(self, task_id: str, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self._request("POST", f"/api/agent/tasks/{task_id}/progress", {"steps": steps}, timeout=8.0)

    def report_complete(
        self,
        task_id: str,
        summary: str,
        link: Optional[str] = None,
        link_text: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        evidence: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"/api/agent/tasks/{task_id}/complete",
            {
                "result": {
                    "summary": summary,
                    "link": link,
                    "linkText": link_text,
                    "metadata": metadata or {},
                },
                "evidence": evidence or [],
            },
            timeout=10.0,
        )

    def report_fail(
        self,
        task_id: str,
        code: str,
        message: str,
        suggestion: str,
        failed_step_index: Optional[int] = None,
        degraded_to_guide: bool = False,
        local_screenshot_path: Optional[str] = None,
        evidence: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"/api/agent/tasks/{task_id}/fail",
            {
                "error": {
                    "code": code,
                    "message": message,
                    "suggestion": suggestion,
                    "failedStepIndex": failed_step_index,
                    "degradedToGuide": degraded_to_guide,
                    "localScreenshotPath": local_screenshot_path,
                },
                "evidence": evidence or [],
            },
            timeout=10.0,
        )

    def upload_screenshot(self, task_id: str, stage: str, data_base64: str) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"/api/agent/tasks/{task_id}/screenshot",
            {"stage": stage, "dataBase64": data_base64},
            timeout=15.0,
        )
