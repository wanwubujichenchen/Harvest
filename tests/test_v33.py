from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from qqred.config import Config, LoggingConfig, SessionConfig, UiConfig
from qqred.webui.api import DesktopApi
from qqred.webui.paths import resolve_data_dir, resolve_log_dir


class LogPathTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "config.yaml"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_default_log_dir_follows_data_dir(self) -> None:
        config = Config(
            session=SessionConfig(window_mode="independent_windows"),
            app={"data_dir": "runtime"},
        )
        self.assertEqual(
            resolve_log_dir(config, self.config_path),
            resolve_data_dir(config, self.config_path),
        )

    def test_relative_and_absolute_log_dir(self) -> None:
        config = Config(
            session=SessionConfig(window_mode="independent_windows"),
            logging=LoggingConfig(dir="logs"),
        )
        self.assertEqual(
            resolve_log_dir(config, self.config_path), (self.root / "logs").resolve()
        )
        absolute = self.root / "absolute-logs"
        config.logging.dir = str(absolute)
        self.assertEqual(resolve_log_dir(config, self.config_path), absolute.resolve())

    def test_blank_log_dir_uses_data_dir(self) -> None:
        config = Config(
            session=SessionConfig(window_mode="independent_windows"),
            logging=LoggingConfig(dir="   "),
        )
        self.assertEqual(
            resolve_log_dir(config, self.config_path),
            resolve_data_dir(config, self.config_path),
        )

    def test_repo_url_validation(self) -> None:
        self.assertEqual(UiConfig().repo_url, "https://github.com/wanwubujichenchen/HongBao-Hunter")
        with self.assertRaises(ValidationError):
            UiConfig(repo_url="github.com/foo/bar")
        self.assertEqual(UiConfig(repo_url=" https://example.com/x ").repo_url, "https://example.com/x")


class PathsApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "config.yaml"
        self.config = Config(
            session=SessionConfig(window_mode="independent_windows"),
            logging=LoggingConfig(dir="logs"),
        )
        self.api = DesktopApi(self.config, self.config_path)

    def tearDown(self) -> None:
        self.api._shutdown()
        self.tmp.cleanup()

    def test_paths_status(self) -> None:
        data = self.api.paths_status()
        self.assertTrue(data["ok"])
        self.assertEqual(data["log_dir"], str((self.root / "logs").resolve()))
        self.assertEqual(data["data_dir"], str((self.root / "data").resolve()))
        self.assertTrue(data["log_dir_custom"])
        self.assertTrue(data["log_writable"])
        self.assertIn("github.com", data["repo_url"])

    def test_scheduler_log_writes_to_custom_dir(self) -> None:
        self.api.scheduler_log_event("schedule_probe", note="ok")
        log_file = next((self.root / "logs").glob("events-*.jsonl"))
        content = log_file.read_text(encoding="utf-8")
        self.assertIn('"run_id": "scheduler"', content)
        self.assertIn("schedule_probe", content)
        self.assertFalse((self.root / "data").exists())

    def test_choose_log_dir_without_window(self) -> None:
        result = self.api.choose_log_dir()
        self.assertFalse(result["ok"])
        self.assertIn("窗口尚未就绪", result["error"])

    def test_open_url_rejects_other_schemes(self) -> None:
        for url in ("file:///C:/Windows", "javascript:alert(1)", ""):
            result = self.api.open_url(url)
            self.assertFalse(result["ok"], url)


if __name__ == "__main__":
    unittest.main()
