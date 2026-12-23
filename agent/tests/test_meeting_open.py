"""Regression tests for app launch and confirmation. No desktop interaction."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lobster_agent.config import AgentConfig
from lobster_agent.drivers.macos import MacOSDriver
from lobster_agent.executors import EXECUTORS
from lobster_agent.executors.base import AgentTaskError, TaskContext
from lobster_agent.safety import ControlState


APP = "/Applications/TencentMeeting.app"


def context(intent, uia=False):
    driver = Mock()
    driver.wait_window.return_value = {"process": "腾讯会议", "ax": uia}
    driver.window_contains_any.return_value = False
    client = Mock()
    client.report_progress.return_value = {}
    evidence = Mock()
    evidence.capture_screenshot.return_value = {}
    return TaskContext(
        {"id": "test", "intent": intent, "params": {"meetingCode": "123456789"}},
        AgentConfig(execute=True, enable_guide_card=False), driver, client, ControlState(),
        evidence, {"wemeet": True, "wemeetPath": APP, "uia": uia},
    )


class MeetingTests(unittest.TestCase):
    def test_open_only_needs_no_accessibility_or_clipboard(self):
        ctx = context("meeting_open")
        result = EXECUTORS[ctx.intent](ctx)
        self.assertIn("前台", result.summary)
        ctx.driver.launch_uri.assert_called_once_with("wemeet://page/home")
        ctx.driver.launch_executable.assert_not_called()
        ctx.driver.click_control.assert_not_called()
        ctx.driver.set_clipboard.assert_not_called()
        ctx.driver.get_clipboard.assert_not_called()
        ctx.evidence.capture_screenshot.assert_not_called()

    def test_launch_error_or_absent_window_never_counts_as_open(self):
        for failure, code in [(True, "ERR_APP_LAUNCH_FAILED"), (False, "ERR_AGENT_TIMEOUT")]:
            ctx = context("meeting_open")
            ctx.driver.wait_window.return_value = None
            if failure:
                ctx.driver.launch_executable.side_effect = subprocess.CalledProcessError(1, "open")
                ctx.driver.launch_uri.side_effect = OSError()
            with self.assertRaises(AgentTaskError) as err:
                EXECUTORS[ctx.intent](ctx)
            self.assertEqual(err.exception.code, code)
            ctx.driver.launch_uri.assert_called_once_with("wemeet://page/home")

    def test_bundle_fallback_when_home_link_does_not_show_window(self):
        ctx = context("meeting_open")
        ctx.driver.wait_window.side_effect = [None, {"process": "腾讯会议", "ax": False}]
        self.assertIn("前台", EXECUTORS[ctx.intent](ctx).summary)
        ctx.driver.launch_uri.assert_called_once_with("wemeet://page/home")
        ctx.driver.launch_executable.assert_called_once_with(APP)

    def test_missing_client(self):
        ctx = context("meeting_open")
        ctx.installed_apps = {}
        with self.assertRaises(AgentTaskError) as err:
            EXECUTORS[ctx.intent](ctx)
        self.assertEqual(err.exception.code, "ERR_APP_NOT_INSTALLED")
        ctx.driver.launch_executable.assert_not_called()

    def test_mac_requires_visible_window_of_target_app(self):
        driver = MacOSDriver()
        driver._meeting_app = APP
        driver.has_accessibility = Mock(return_value=False)
        driver._front_window = Mock(side_effect=[
            None, {"name": "腾讯会议", "path": "/Applications/Other.app"},
            {"name": "腾讯会议", "path": APP},
        ])
        with patch("lobster_agent.drivers.macos.time.sleep"):
            self.assertEqual(driver.wait_window(["腾讯会议"]), {"process": "腾讯会议", "ax": False})
        self.assertEqual(driver._front_window.call_count, 3)

    def test_no_accessibility_requires_manual_confirmation(self):
        for intent in ("meeting_join", "meeting_create"):
            ctx = context(intent)
            with self.assertRaises(AgentTaskError) as err:
                EXECUTORS[intent](ctx)
            self.assertEqual(err.exception.code, "ERR_MEETING_CONFIRM_REQUIRED")
            ctx.driver.get_clipboard.assert_not_called()
            ctx.driver.send_hotkey.assert_not_called()
            ctx.driver.click_control.assert_not_called()
            if intent == "meeting_create":
                ctx.driver.launch_uri.assert_called_once_with("wemeet://page/home")
            else:
                ctx.driver.launch_uri.assert_called_once_with("wemeet://page/inmeeting?meeting_code=123456789")

    @patch("time.sleep")
    def test_home_screen_does_not_prove_meeting_started(self, _sleep):
        for intent in ("meeting_create", "meeting_join"):
            ctx = context(intent, uia=True)
            ctx.driver.window_contains_any.side_effect = lambda win, keywords: "共享屏幕" in keywords
            with self.assertRaises(AgentTaskError) as err:
                EXECUTORS[intent](ctx)
            self.assertEqual(err.exception.code, "ERR_MEETING_CONFIRM_REQUIRED")
            ctx.driver.get_clipboard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
