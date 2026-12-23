#!/usr/bin/env python3
"""
End-to-end automated verification for Lobster Brain v0.2 (Server + Real-Machine Agent).
Runs on an isolated test port (3499) with AGENT_TOKEN enabled, zero manual interaction.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
AGENT_DIR = ROOT / "agent"
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from lobster_agent.config import AgentConfig
from lobster_agent.doctor import run_doctor
from lobster_agent.runner import AgentRunner
from lobster_agent.safety import validate_task_whitelist

TEST_PORT = 3499
TEST_URL = f"http://127.0.0.1:{TEST_PORT}"
TEST_TOKEN = secrets.token_hex(24)


def api_json(method: str, path: str, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(f"{TEST_URL}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def wait_task_done(task_id: str, timeout: float = 12.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, resp = api_json("GET", f"/api/tasks/{task_id}")
        task = resp["task"]
        if task["status"] in ("success", "failed"):
            return task
        time.sleep(0.2)
    raise AssertionError(f"Task {task_id} did not finish within {timeout}s")


def main() -> int:
    # 1. Unit test: Agent whitelist defense-in-depth
    ok, code, _, _ = validate_task_whitelist({"intent": "rm_rf", "params": {}})
    assert not ok and code == "ERR_UNSUPPORTED", "Whitelist must block unknown intent"
    ok, code, _, _ = validate_task_whitelist({"intent": "meeting_join", "params": {"meetingCode": "12"}})
    assert not ok and code == "ERR_MEETING_CODE", "Whitelist must reject 2-digit meeting code"
    ok, _, _, _ = validate_task_whitelist({"intent": "meeting_join", "params": {"meetingCode": "1234"}})
    assert ok, "Whitelist should allow valid meeting_join"
    assert validate_task_whitelist({"intent": "meeting_open"})[0]
    print("[PASS] 1. Agent whitelist unit checks")

    # 2. Start isolated server with AGENT_TOKEN & isolated DATA_DIR
    tmp_data_dir = tempfile.mkdtemp(prefix="lobster-data-")
    env = os.environ.copy()
    env["LISTEN_HOST"] = "127.0.0.1"
    env["PORT"] = str(TEST_PORT)
    env["AGENT_TOKEN"] = TEST_TOKEN
    env["HEARTBEAT_TTL_MS"] = "6000"
    env["DATA_DIR"] = tmp_data_dir
    server_proc = subprocess.Popen(
        ["node", str(ROOT / "server.js")],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    runner = None
    worker_thread = None
    try:
        # Wait for health
        for _ in range(30):
            if server_proc.poll() is not None:
                raise RuntimeError("Check that test port 3499 is free")
            try:
                status, h = api_json("GET", "/api/health")
                if status == 200 and h.get("ok"):
                    break
            except Exception:
                time.sleep(0.2)
        else:
            raise AssertionError("Server did not start")
        print("[PASS] 2. Server booted with AGENT_TOKEN auth enabled")

        # 3. Verify unauthorized agent register is rejected (401)
        code_status, err_body = api_json("POST", "/api/agent/register", {"deviceId": "BAD-DEV"})
        assert code_status == 401 and not err_body.get("ok"), f"Expected 401, got {code_status}"
        print("[PASS] 3. Unauthorized agent rejected with HTTP 401")

        # 4. Run --doctor programmatically
        tmp_evidence = Path(tmp_data_dir) / "agent-evidence"
        cfg = AgentConfig(
            server_url=TEST_URL,
            device_id="TEST-REAL-01",
            device_name="TEST-REAL-01 (E2E)",
            token=TEST_TOKEN,
            execute=False,  # Safe dry-run so tests never pop real OS windows
            enable_hud=False,
            enable_guide_card=False,
            heartbeat_interval_sec=1.5,
            claim_wait_ms=2000,
            evidence_dir=tmp_evidence,
        )
        rc = run_doctor(cfg, as_json=True)
        assert rc == 0, "Doctor check failed"
        print("[PASS] 4. --doctor self-check passed")

        # 5. Start real AgentRunner in background thread
        runner = AgentRunner(cfg)
        worker_thread = threading.Thread(target=runner.start, daemon=True)
        worker_thread.start()

        # Wait until registered and online
        for _ in range(30):
            _, dev_resp = api_json("GET", "/api/devices")
            found = [d for d in dev_resp["devices"] if d["id"] == "TEST-REAL-01" and d["online"]]
            if found:
                break
            time.sleep(0.2)
        else:
            raise AssertionError("Agent failed to register")
        print("[PASS] 5. Agent registered & visible in /api/devices")

        # 6. Scenario A: movie_play dispatched to REAL agent (auto-routing!)
        status, create_resp = api_json("POST", "/api/tasks", {"instruction": "我想看科幻片"})
        assert status == 201 and create_resp["ok"]
        t_movie = wait_task_done(create_resp["task"]["id"])
        assert t_movie["status"] == "success", f"movie_play failed: {t_movie}"
        assert t_movie["device"] == "TEST-REAL-01", f"Expected auto-route to TEST-REAL-01, got {t_movie['device']}"
        assert t_movie["executionMode"] == "dry-run"
        assert t_movie["result"]["link"] and "bilibili.com" in t_movie["result"]["link"]
        assert (tmp_evidence / t_movie["id"] / "audit.jsonl").exists(), "Audit log must be saved locally"
        print(f"[PASS] 6. Scenario A (movie_play) -> {t_movie['result']['summary']} | {t_movie['result']['link']}")

        for instruction in ["帮我打开腾讯会议", "启动腾讯会议", "把腾讯会议打开"]:
            _, response = api_json("POST", "/api/tasks", {"instruction": instruction})
            opened = wait_task_done(response["task"]["id"])
            assert opened["intent"] == "meeting_open" and opened["params"] == {}
            assert opened["status"] == "success" and "未实际打开" in opened["result"]["summary"]
            assert len(opened["steps"]) == 2
        print("[PASS] Open-only commands never create a meeting")

        # 7. Scenario B1: meeting_join dispatched to REAL agent
        _, r2 = api_json("POST", "/api/tasks", {"instruction": "加入腾讯会议，会议码1234"})
        t_join = wait_task_done(r2["task"]["id"])
        assert t_join["status"] == "success" and "1234" in t_join["result"]["summary"]
        assert all(s["status"] == "done" for s in t_join["steps"])
        print(f"[PASS] 7. Scenario B1 (meeting_join) -> {t_join['result']['summary']}")

        # 8. Scenario B2: meeting_create dispatched to REAL agent
        _, r3 = api_json("POST", "/api/tasks", {"instruction": "创建一个腾讯会议"})
        t_create = wait_task_done(r3["task"]["id"])
        assert t_create["intent"] == "meeting_create" and t_create["status"] == "success" and t_create["result"]["link"]
        print(f"[PASS] 8. Scenario B2 (meeting_create) -> {t_create['result']['summary']}")

        # 9. NLU validation: invalid meeting code vs missing param vs unsupported
        _, r_bad_code = api_json("POST", "/api/tasks", {"instruction": "加入腾讯会议，会议码12"})
        t_bad = wait_task_done(r_bad_code["task"]["id"])
        assert t_bad["status"] == "failed" and t_bad["error"]["code"] == "ERR_MEETING_CODE"

        _, r_missing = api_json("POST", "/api/tasks", {"instruction": "加入会议但忘了会议码"})
        t_miss = wait_task_done(r_missing["task"]["id"])
        assert t_miss["status"] == "failed" and t_miss["error"]["code"] == "ERR_MISSING_PARAM"

        _, r_unsup = api_json("POST", "/api/tasks", {"instruction": "帮我订一张明天去上海的高铁票"})
        t_unsup = wait_task_done(r_unsup["task"]["id"])
        assert t_unsup["status"] == "failed" and t_unsup["error"]["code"] == "ERR_UNSUPPORTED"
        print("[PASS] 9. NLU error codes (ERR_MEETING_CODE / ERR_MISSING_PARAM / ERR_UNSUPPORTED)")

        # 10. Remote pause -> blocks new tasks -> remote resume -> one-click retry succeeds (self-heal!)
        st_p, p_resp = api_json("POST", "/api/devices/TEST-REAL-01/pause")
        assert st_p == 200 and p_resp["device"]["paused"] is True

        _, r_paused = api_json("POST", "/api/tasks", {"instruction": "加入腾讯会议 56789"})
        t_paused = wait_task_done(r_paused["task"]["id"])
        assert t_paused["status"] == "failed" and t_paused["error"]["code"] == "ERR_AGENT_PAUSED"

        st_r, r_resp = api_json("POST", "/api/devices/TEST-REAL-01/resume")
        assert st_r == 200 and r_resp["device"]["paused"] is False

        _, r_retry = api_json("POST", f"/api/tasks/{t_paused['id']}/retry", {})
        t_retry = wait_task_done(r_retry["task"]["id"])
        assert t_retry["status"] == "success" and t_retry["retryOf"] == t_paused["id"]
        print("[PASS] 10. Remote pause -> ERR_AGENT_PAUSED -> resume -> one-click retry succeeded")

        # 11. Stats verification (P50, realTaskCount, selfHealRate, firstTrySuccessRate)
        _, stats_resp = api_json("GET", "/api/stats")
        stats = stats_resp["stats"]
        assert stats["realDevicesOnline"] >= 1
        assert stats["realTaskCount"] >= 4
        assert stats["selfHealRate"] is not None and stats["selfHealRate"] > 0
        assert stats["p50DurationMs"] > 0
        print(
            f"[PASS] 11. Dashboard stats verified | total={stats['total']} real={stats['realTaskCount']} "
            f"rate={stats['successRate']}% selfHeal={stats['selfHealRate']}% p50={stats['p50DurationMs']}ms"
        )

        # This fixture has no worker. No desktop request is ever issued.
        device = "TEST-MEETING-NO-WORKER"
        auth = {"X-Agent-Token": TEST_TOKEN}
        reg, _ = api_json("POST", "/api/agent/register", {
            "deviceId": device, "mode": "execute", "installedApps": {"meetingHelper": True},
        }, auth)
        assert reg == 200
        for instruction, expected in [("发起快速会议", "create"), ("创建腾讯会议", "create"),
                                      ("设置个人会议号后发起快速会议", "create"),
                                      ("加入腾讯会议 000 000 000", "000000000")]:
            payload = {"instruction": instruction, "deviceId": device}
            status, challenge = api_json("POST", "/api/tasks", payload)
            assert status == 409 and challenge["confirmMeeting"] == expected
            payload["confirmMeeting"] = expected
            status, _ = api_json("POST", "/api/tasks", payload, {"Origin": "https://example.invalid"})
            assert status == 403
            status, _ = api_json("POST", "/api/tasks", payload, {"Host": "remote.invalid"})
            assert status == 403
            status, reservation = api_json("POST", "/api/tasks", payload)
            assert status == 201 and reservation["task"]["meetingConfirmed"] is True
            if instruction.endswith("发起快速会议"):
                assert reservation["task"]["intent"] == "meeting_create"
                assert reservation["task"]["params"] == {}
            task_id = reservation["task"]["id"]
            assert reservation["task"]["device"] == device
            api_json("POST", f"/api/tasks/{task_id}/cancel", {})
            status, _ = api_json("POST", f"/api/tasks/{task_id}/retry", {"deviceId": device})
            assert status == 409
        print("[PASS] 12. Real meeting gate, origin checks and retry confirmation on isolated queue")
        print("\n🎉 ALL 12 E2E REAL-MACHINE AGENT TESTS PASSED!")
        return 0
    finally:
        if runner:
            runner.stop()
        server_proc.terminate()
        try:
            server_proc.wait(timeout=5)
        except Exception:
            server_proc.kill()
            server_proc.wait()
        shutil.rmtree(tmp_data_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
