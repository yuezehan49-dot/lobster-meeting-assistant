"""No real meetings or app launches. All helper and server calls are synthetic."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lobster_agent.config import AgentConfig
from lobster_agent.executors import EXECUTORS
from lobster_agent.executors.base import AgentTaskError, TaskContext
from lobster_agent.executors.mac_meeting import route_for
from lobster_agent.drivers.meeting_helper import HelperError, personal_room_number
from lobster_agent.drivers.macos import MacOSDriver
from lobster_agent.safety import ControlState


def ready():
    return {"windows": 2, "active": False, "login": False, "assistReady": True, "directAvailable": True,
            "entryDefaults": {"micOn": False, "cameraOn": False}}


def setup(join=True, quick=False):
    task = {"id": "T-check", "intent": "meeting_join" if join else "meeting_create",
            "params": {"meetingCode": "000000000"} if join else {}, "meetingConfirmed": True, "status": "executing"}
    if quick:
        task["instruction"] = "发起快速会议"
    driver = Mock()
    driver.meeting_activity.return_value = False
    driver.meeting_helper.check.return_value = {"trusted": True, "running": True, "ui": ready()}
    client = Mock()
    client.report_progress.return_value = {"task": task}
    return TaskContext(task, AgentConfig(execute=True), driver, client, ControlState(), Mock(),
                       {"meetingHelper": True, "wemeetPath": "/Applications/TencentMeeting.app"})


def run(ctx):
    return EXECUTORS[ctx.intent](ctx)


class MacMeetingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.setting = Path(folder.name) / "personal-meeting"
        self.setting.write_text("0000000000\n")
        self.setting.chmod(0o600)
        setting = patch("lobster_agent.drivers.meeting_helper.PERSONAL_ROOM", self.setting)
        setting.start()
        self.addCleanup(setting.stop)

    def test_private_setting(self):
        self.assertEqual(personal_room_number(), "0000000000")
        self.setting.chmod(0o644)
        with self.assertRaisesRegex(HelperError, "ERR_PERSONAL_ROOM"):
            personal_room_number()
        self.setting.chmod(0o600)
        for bad in ["000000000", "00000000000", "abcdefghij", ""]:
            self.setting.write_text(bad)
            ctx = setup(False, True)
            ctx.driver.request_personal_room.side_effect = HelperError("ERR_PERSONAL_ROOM")
            with self.assertRaisesRegex(AgentTaskError, "ERR_PERSONAL_ROOM"):
                run(ctx)
            ctx.driver.launch_uri.assert_not_called()
            ctx.driver.meeting_helper.execute.assert_not_called()

    @patch("lobster_agent.drivers.macos.subprocess.run")
    def test_activity_guard_scoped_to_one_tencent_process(self, probe):
        s = 'pid 51(TencentMeeting): [0x15] 00:01:22 PreventUserIdleSystemSleep named: "Describe Activity Type"'
        d = s.replace("SystemSleep", "DisplaySleep")
        for other in [d.replace("51(", "52("), d.replace("TencentMeeting", "Other"), ""]:
            probe.return_value.stdout = s + "\n" + other
            self.assertFalse(MacOSDriver().meeting_activity())
        probe.return_value.stdout = s + "\n" + d
        self.assertTrue(MacOSDriver().meeting_activity())

    def test_requires_user_confirmation(self):
        for join, quick in [(True, False), (False, False), (False, True)]:
            ctx = setup(join, quick)
            ctx.task.pop("meetingConfirmed")
            with self.assertRaisesRegex(AgentTaskError, "ERR_CONFIRMATION"):
                run(ctx)
            ctx.driver.launch_uri.assert_not_called()
            ctx.driver.meeting_helper.execute.assert_not_called()

    def test_missing_grant_and_invalid_number(self):
        for mode in ["noaccess", "short", "existing"]:
            ctx = setup()
            if mode == "noaccess":
                ctx.driver.meeting_helper.check.return_value["trusted"] = False
            elif mode == "short":
                ctx.params["meetingCode"] = "1234"
            else:
                ctx.driver.meeting_helper.check.return_value["ui"]["active"] = True
            with self.assertRaises(AgentTaskError):
                run(ctx)
            ctx.driver.meeting_helper.execute.assert_not_called()
            ctx.driver.launch_uri.assert_not_called()

    def test_unknown_or_enabled_media_blocks_both_routes(self):
        for join in [False, True]:
            for values in ({}, {"micOn": True, "cameraOn": False}, {"micOn": False, "cameraOn": True}):
                with self.assertRaisesRegex(HelperError, "ERR_DEFAULTS"):
                    route_for(dict(ready(), entryDefaults=values), join)

    def test_direct_rejects_unverified_target(self):
        ctx = setup()

        def direct(kind, code, permit, route):
            self.assertEqual(route, "direct")
            permit(True)
            return {"result": {"muted": True, "cameraOff": True, "joined": True}}

        ctx.driver.meeting_helper.execute.side_effect = direct
        with self.assertRaisesRegex(AgentTaskError, "ERR_MEETING_CONFIRM_REQUIRED"):
            run(ctx)

    def test_join_existing_blank_form_and_verify(self):
        ctx = setup()
        ctx.driver.meeting_helper.check.return_value["ui"]["joinForm"] = {"readyForInput": True}

        def form(kind, code, permit, route):
            self.assertEqual(route, "form")
            permit(False)
            permit(True)
            return {"result": {"muted": True, "cameraOff": True, "joined": True}}

        ctx.driver.meeting_helper.execute.side_effect = form
        self.assertTrue(run(ctx).metadata["muted"])
        ctx.driver.launch_uri.assert_not_called()

    def test_pause_or_cancel_at_final_gate_blocks_quick_launch(self):
        for response in ({"cancelled": True}, {"control": {"paused": True, "pausedBy": "remote"}}, {}):
            ctx = setup(False, True)
            ctx.client.report_progress.side_effect = lambda *args, **kw: response if kw.get("detail", "").startswith("复核") else {}
            ctx.driver.meeting_helper.execute.side_effect = lambda kind, code, permit, route: permit(True)
            with self.assertRaises(AgentTaskError):
                run(ctx)
            self.assertEqual([c.args[0] for c in ctx.driver.launch_uri.call_args_list], ["wemeet://page/home"])
            ctx.driver.meeting_helper.execute.assert_called_once()

    def test_quick_refuses_existing_meeting_and_override(self):
        for case in ("active", "extra_params", "activity"):
            ctx = setup(False, True)
            if case == "active":
                ctx.driver.meeting_helper.check.return_value["ui"]["active"] = True
            elif case == "extra_params":
                ctx.params["meetingCode"] = "9999999999"
            else:
                ctx.driver.meeting_activity.return_value = True
            with self.assertRaises(AgentTaskError):
                run(ctx)
            ctx.driver.meeting_helper.execute.assert_not_called()
            ctx.driver.launch_uri.assert_not_called()

    def test_quick_late_activity_blocks_permission(self):
        ctx = setup(False, True)
        ctx.driver.meeting_activity.side_effect = [False, False, True]
        ctx.driver.meeting_helper.execute.side_effect = lambda kind, code, permit, route: permit(True)
        with self.assertRaisesRegex(AgentTaskError, "ERR_MEETING_BUSY"):
            run(ctx)

    def test_first_setup_then_single_click(self):
        self.setting.unlink()
        for i in range(2):
            ctx = setup(False, True)
            ctx.driver.request_personal_room.return_value = "0000000001"

            def enter(kind, code, permit, route):
                self.assertEqual(code, "0000000001")
                permit(True)
                return {"result": {"joined": True, "targetVerified": True, "cameraOff": True, "muted": True}}

            ctx.driver.meeting_helper.execute.side_effect = enter
            result = run(ctx)
            self.assertEqual(ctx.driver.request_personal_room.call_count, 1 - i)
            self.assertEqual(personal_room_number(), "0000000001")
            self.assertEqual(self.setting.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("0000000001", repr((result, ctx.client.mock_calls, ctx.evidence.mock_calls)))

    def test_change_room_cancel_preserves_old_setting(self):
        ctx = setup(False, True)
        ctx.instruction = ctx.task["instruction"] = "设置个人会议号后发起快速会议"
        ctx.driver.request_personal_room.side_effect = HelperError("ERR_PERSONAL_ROOM")
        with self.assertRaisesRegex(AgentTaskError, "ERR_PERSONAL_ROOM"):
            run(ctx)
        ctx.driver.meeting_helper.execute.assert_not_called()
        self.assertEqual(personal_room_number(), "0000000000")

    def test_quick_direct_only_once_private_result(self):
        ctx = setup(False, True)

        def enter(kind, code, permit, route):
            self.assertEqual((kind, code, route), ("meeting_join", "0000000000", "direct"))
            permit(True)
            permit(False)
            return {"result": {"joined": True, "targetVerified": True, "cameraOff": True, "muted": True}}

        ctx.driver.meeting_helper.execute.side_effect = enter
        result = run(ctx)
        self.assertTrue(result.metadata["inMeeting"])
        self.assertIsNone(result.link)
        self.assertNotIn("0000000000", repr((result, ctx.evidence.mock_calls, ctx.client.mock_calls, ctx.task)))
        ctx.driver.meeting_helper.execute.assert_called_once()
        ctx.driver.launch_uri.assert_called_once_with("wemeet://page/home")

    def test_unconfirmed_quick_join_cannot_repeat_or_succeed(self):
        for reply in ({"joinFeedback": "invalid"}, {"joinFeedback": "noAck"},
                      {"result": {"joined": True, "muted": True, "cameraOff": True}},
                      {"result": {"joined": True, "targetVerified": True, "muted": False, "cameraOff": True}}):
            ctx = setup(False, True)

            def enter(kind, code, permit, route):
                permit(True)
                return reply

            ctx.driver.meeting_helper.execute.side_effect = enter
            with self.assertRaisesRegex(AgentTaskError, "ERR_MEETING_CONFIRM_REQUIRED"):
                run(ctx)
            ctx.driver.meeting_helper.execute.assert_called_once()
            ctx.driver.launch_uri.assert_called_once_with("wemeet://page/home")

    def test_plain_create_does_not_use_personal_room(self):
        ctx = setup(False)
        with self.assertRaisesRegex(AgentTaskError, "ERR_ENTRY_CONTROL"):
            run(ctx)
        ctx.driver.meeting_helper.execute.assert_not_called()

    def test_verified_host_invitation(self):
        ctx = setup(False)
        ctx.driver.meeting_helper.check.return_value["ui"].update(canCreate=True, assistReady=False)

        def submit(kind, code, permit, route):
            self.assertEqual((kind, route), ("meeting_create", "native"))
            permit(True)
            return {"result": {"created": True, "muted": True, "cameraOff": True,
                               "number": "000000000", "link": "https://meeting.tencent.com/dm/test"}}

        ctx.driver.meeting_helper.execute.side_effect = submit
        self.assertEqual(run(ctx).metadata["meetingCode"], "000000000")
        ctx.driver.meeting_helper.execute.assert_called_once()

    def test_cannot_submit_twice(self):
        ctx = setup()

        def duplicate(kind, code, permit, route):
            permit(True)
            permit(True)

        ctx.driver.meeting_helper.execute.side_effect = duplicate
        with self.assertRaisesRegex(AgentTaskError, "ERR_MEETING_CONFIRM_REQUIRED"):
            run(ctx)


if __name__ == "__main__":
    unittest.main()
