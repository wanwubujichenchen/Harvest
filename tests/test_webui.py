from __future__ import annotations

import tempfile
import threading
import time
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from qqred import __version__
from qqred.adapters.attempt_store import AttemptStore
from qqred.config import Config, SessionConfig, load_config, save_config
from qqred.domain.models import GrabStatus
from qqred.webui.api import DesktopApi

try:  # 无 WebUI 桌面依赖时跳过退出流程测试
    from qqred.webui.app import DesktopApp
except Exception:  # pragma: no cover - 仅测试环境降级
    DesktopApp = None


class WebuiApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.config_path = Path(self.tmp.name) / "config.yaml"
        self.config = Config(
            session=SessionConfig(
                window_title="QQ",
                window_mode="main",
                target_chat="示例群",
            )
        )
        save_config(self.config, self.config_path)
        self.api = DesktopApi(self.config, self.config_path)

    def tearDown(self) -> None:
        self.api._shutdown()
        self.tmp.cleanup()

    def test_bootstrap(self) -> None:
        boot = self.api.bootstrap()
        self.assertTrue(boot["ok"])
        self.assertEqual(boot["version"], __version__)
        self.assertEqual(boot["config"]["session"]["target_chat"], "示例群")
        self.assertFalse(boot["state"]["running"])

    def test_save_config_updates_state(self) -> None:
        payload = self.config.model_dump(mode="json")
        payload["session"]["target_chat"] = "另一个群"
        payload["policy"]["quiet_hours"] = ["22:00-23:00"]
        result = self.api.save_config(payload)
        self.assertTrue(result["ok"])
        self.assertEqual(self.api.poll(0, 0)["state"]["target"], "另一个群")
        loaded = load_config(self.config_path)
        self.assertEqual(loaded.session.target_chat, "另一个群")
        self.assertEqual(loaded.policy.quiet_hours, ["22:00-23:00"])

    def test_invalid_config_is_rejected(self) -> None:
        payload = self.config.model_dump(mode="json")
        payload["policy"]["allowed_types"] = []
        result = self.api.save_config(payload)
        self.assertFalse(result["ok"])
        self.assertIn("allowed_types", result["error"])

    def test_poll_returns_lines_events_and_state(self) -> None:
        self.api._push_line("hello")
        self.api._push_event(
            {
                "event": "scan_summary",
                "group_name": "测试群",
                "rows": 3,
                "visible_rows": 2,
                "candidates": 1,
                "elapsed_ms": 12.5,
            }
        )
        result = self.api.poll(0, 0)
        self.assertEqual(result["lines"][0]["text"], "hello")
        self.assertEqual(result["events"][0]["record"]["event"], "scan_summary")
        self.assertIn("3 行", result["state"]["scan"])
        self.assertEqual(result["state"]["scan_group"], "测试群")

        again = self.api.poll(result["line_seq"], result["event_seq"])
        self.assertEqual(again["lines"], [])
        self.assertEqual(again["events"], [])

    def test_complete_onboarding_persists(self) -> None:
        self.assertFalse(self.api.config.app.onboarded)
        result = self.api.complete_onboarding()
        self.assertTrue(result["ok"])
        self.assertTrue(self.api.config.app.onboarded)
        self.assertTrue(load_config(self.config_path).app.onboarded)

    def test_environment_status_shape(self) -> None:
        status = self.api.environment_status()
        self.assertTrue(status["ok"])
        self.assertIn("qq_running", status)
        self.assertIn("qq_accessibility", status)
        self.assertIn("qq_path", status)

    def test_save_qq_path_validation(self) -> None:
        missing = self.api.save_qq_path(str(Path(self.tmp.name) / "missing.exe"))
        self.assertFalse(missing["ok"])
        dummy = Path(self.tmp.name) / "QQ.exe"
        dummy.write_text("", encoding="utf-8")
        saved = self.api.save_qq_path(str(dummy))
        self.assertTrue(saved["ok"])
        self.assertEqual(load_config(self.config_path).platform.qq_path, str(dummy))

    def test_approval_event_sets_pending_state(self) -> None:
        self.api._push_event(
            {
                "event": "approval_required",
                "request_id": "req-1",
                "candidate": {
                    "card_type": "normal",
                    "state": "unopened",
                    "title": "恭喜发财",
                    "sender": "tester",
                },
            }
        )
        pending = self.api.poll(0, 0)["state"]["pending_approval"]
        self.assertEqual(pending["id"], "req-1")
        self.assertEqual(pending["candidate"]["title"], "恭喜发财")

    def test_renderer_slow_sets_notice_and_success_clears_it(self) -> None:
        self.api._push_event({"event": "run_started", "mode": "automatic"})
        self.api._push_event({"event": "renderer_slow", "invoke_ms": 2571})
        state = self.api.poll(0, 0)["state"]
        self.assertTrue(state["running"], "变慢只是告警，运行不应停止")
        self.assertIn("2571", state["notice"])

        self.api._push_event(
            {"event": "grab_finished", "status": "success", "amount": "0.01"}
        )
        state = self.api.poll(0, 0)["state"]
        self.assertIsNone(state["notice"])

    def test_qq_missing_event_stops_state(self) -> None:
        self.api._push_event({"event": "run_started", "mode": "automatic"})
        self.api._push_event({"event": "qq_missing", "pids": []})
        self.api._push_event({"event": "runner_exit", "code": 2})
        state = self.api.poll(0, 0)["state"]
        self.assertFalse(state["running"])
        self.assertIn("QQ", state["last_error"])

    def test_stats_returns_summary_and_groups(self) -> None:
        data_dir = Path(self.tmp.name) / "data"
        store = AttemptStore(data_dir / "attempts.sqlite3")
        store.start_run(
            "run-1", "automatic", started_at=datetime(2026, 1, 1, 10, 0)
        )
        store.start(
            "key-1", "row-1", run_id="run-1", group_name="群A", account="me"
        )
        store.finish("key-1", GrabStatus.SUCCESS, amount=Decimal("0.01"))
        store.finish_run("run-1", "success")
        store.close()

        result = self.api.stats("all")
        self.assertTrue(result["ok"])
        self.assertEqual(result["summary"]["success_count"], 1)
        self.assertEqual(result["summary"]["amount"], "0.01")
        self.assertEqual(result["groups"][0]["group_name"], "群A")
        self.assertEqual(result["runs"][0]["run_id"], "run-1")


class _FakeExitWindow:
    def __init__(self) -> None:
        self.evaluate_entered = threading.Event()
        self.evaluate_release = threading.Event()
        self.evaluate_release.set()
        self.evaluate_result = True
        self.hide_called = False

    def evaluate_js(self, _script: str) -> bool:
        self.evaluate_entered.set()
        self.evaluate_release.wait(2)
        return self.evaluate_result

    def hide(self) -> None:
        self.hide_called = True


class _FakeExitApi:
    def __init__(self) -> None:
        self.shutdowns = 0

    def _shutdown(self) -> None:
        self.shutdowns += 1


class _FakeExitTray:
    def __init__(self) -> None:
        self.stops = 0
        self.hints = 0

    def stop_icon(self) -> None:
        self.stops += 1

    def hint_once(self) -> None:
        self.hints += 1


@unittest.skipIf(DesktopApp is None, "WebUI 桌面依赖不可用")
class DesktopExitFlowTest(unittest.TestCase):
    def _app(self, *, tray=None):
        app = DesktopApp.__new__(DesktopApp)
        app.quitting = False
        app.tray = tray
        app._exit_prompt_pending = False
        app._exit_watchdog_seconds = None
        app.window = _FakeExitWindow()
        return app

    def test_closing_returns_without_blocking_ui_thread(self) -> None:
        app = self._app(tray=_FakeExitTray())
        app.window.evaluate_release.clear()
        started = time.monotonic()
        result = app._on_closing()
        elapsed = time.monotonic() - started
        self.assertFalse(result)
        self.assertLess(elapsed, 0.5)
        self.assertTrue(app.window.evaluate_entered.wait(1))
        app.window.evaluate_release.set()
        deadline = time.monotonic() + 1
        while app._exit_prompt_pending and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(app._exit_prompt_pending)

    def test_closing_allows_close_when_quitting_or_no_tray(self) -> None:
        app = self._app(tray=_FakeExitTray())
        app.quitting = True
        self.assertTrue(app._on_closing())
        app.quitting = False
        app.tray = None
        self.assertTrue(app._on_closing())

    def test_prompt_falls_back_to_tray(self) -> None:
        tray = _FakeExitTray()
        app = self._app(tray=tray)
        app.window.evaluate_result = False
        app._exit_prompt_pending = True
        app._request_exit_prompt()
        self.assertTrue(app.window.hide_called)
        self.assertEqual(tray.hints, 1)
        self.assertFalse(app._exit_prompt_pending)

    def test_quit_shuts_down_and_closes_once(self) -> None:
        app = self._app(tray=_FakeExitTray())
        app.api = _FakeExitApi()
        closed = []
        app._close_window = lambda: closed.append(True)
        app.quit()
        app.quit()
        self.assertTrue(app.quitting)
        self.assertEqual(app.api.shutdowns, 1)
        self.assertEqual(app.tray.stops, 1)
        self.assertEqual(closed, [True])


class UpdateCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.config_path = Path(self.tmp.name) / "config.yaml"
        self.config = Config(session=SessionConfig(window_title="测试群"))
        self.config.ui.repo_url = "https://github.com/wanwubujichenchen/Harvest"
        save_config(self.config, self.config_path)
        self.api = DesktopApi(self.config, self.config_path)

    def tearDown(self) -> None:
        self.api._shutdown()
        self.tmp.cleanup()

    def test_version_compare(self) -> None:
        from qqred.webui.api import _is_newer

        self.assertTrue(_is_newer("v1.2.0", "1.1.0"))
        self.assertTrue(_is_newer("1.10.0", "1.9.9"))
        self.assertFalse(_is_newer("v1.1.0", "1.1.0"))
        self.assertFalse(_is_newer("1.1", "1.1.0"))

    def test_parse_repo(self) -> None:
        from qqred.webui.api import _parse_github_repo

        self.assertEqual(_parse_github_repo("https://github.com/a/b/"), ("a", "b"))
        self.assertEqual(_parse_github_repo("https://github.com/a/b.git"), ("a", "b"))
        self.assertIsNone(_parse_github_repo("https://example.com/a/b"))
        self.assertIsNone(_parse_github_repo(""))

    def _response(self, tag: str):
        import json

        class _Response:
            def read(self):
                return json.dumps(
                    {
                        "tag_name": tag,
                        "html_url": f"https://github.com/a/b/releases/tag/{tag}",
                        "name": tag,
                    }
                ).encode()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return _Response()

    def test_check_update_reports_newer_release(self) -> None:
        from unittest import mock

        with mock.patch(
            "qqred.webui.api.urllib.request.urlopen",
            return_value=self._response("v9.9.9"),
        ):
            result = self.api.check_update()
        self.assertTrue(result["ok"])
        self.assertTrue(result["has_update"])
        self.assertEqual(result["latest"], "9.9.9")
        self.assertEqual(result["url"], "https://github.com/a/b/releases/tag/v9.9.9")

    def test_check_update_when_current_is_latest(self) -> None:
        from unittest import mock

        with mock.patch(
            "qqred.webui.api.urllib.request.urlopen",
            return_value=self._response(f"v{__version__}"),
        ):
            result = self.api.check_update()
        self.assertTrue(result["ok"])
        self.assertFalse(result["has_update"])

    def test_check_update_network_error(self) -> None:
        import urllib.error
        from unittest import mock

        with mock.patch(
            "qqred.webui.api.urllib.request.urlopen",
            side_effect=urllib.error.URLError("boom"),
        ):
            result = self.api.check_update()
        self.assertFalse(result["ok"])
        self.assertIn("检查失败", result["error"])


if __name__ == "__main__":
    unittest.main()
