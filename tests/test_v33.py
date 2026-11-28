from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from pydantic import ValidationError

from qqred.adapters.jsonl_log import JsonlLogger
from qqred.config import (
    Config,
    LoggingConfig,
    SessionConfig,
    UiConfig,
    load_config,
    save_config,
)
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
        self.assertEqual(UiConfig().repo_url, "https://github.com/wanwubujichenchen/Harvest")
        with self.assertRaises(ValidationError):
            UiConfig(repo_url="github.com/foo/bar")
        self.assertEqual(UiConfig(repo_url=" https://example.com/x ").repo_url, "https://example.com/x")

    def test_qq_restart_prompt_default(self) -> None:
        self.assertTrue(UiConfig().qq_restart_prompt_enabled)
        self.assertFalse(UiConfig().qq_launch_shortcut)
        config = Config(
            session=SessionConfig(window_mode="independent_windows"),
            ui=UiConfig(qq_restart_prompt_enabled=False),
        )
        self.assertFalse(config.ui.qq_restart_prompt_enabled)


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


class _FakeMigrationWorker:
    def __init__(self) -> None:
        self.paused = False
        self.resumed = False
        self.updated: Path | None = None
        self.stopped = False

    def is_alive(self) -> bool:
        return not self.stopped

    def pause(self) -> None:
        self.paused = True

    def wait_paused(self, _timeout: float) -> bool:
        return True

    def resume(self) -> None:
        self.resumed = True

    def update_log_dir(self, path: Path) -> None:
        self.updated = Path(path)

    def stop(self) -> None:
        self.stopped = True

    def join(self, _timeout: float | None = None) -> None:
        pass


class LogMigrationApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "config.yaml"
        self.old_dir = (self.root / "oldlogs").resolve()
        self.new_dir = (self.root / "newlogs").resolve()
        self.old_dir.mkdir(parents=True)
        (self.old_dir / "events-20260101.jsonl").write_text(
            '{"event":"one"}\n', encoding="utf-8"
        )
        (self.old_dir / "scheduler-20260101.jsonl").write_text(
            '{"event":"two"}\n', encoding="utf-8"
        )
        config = Config(
            session=SessionConfig(window_mode="independent_windows"),
            logging=LoggingConfig(dir=str(self.old_dir)),
        )
        save_config(config, self.config_path)
        self.api = DesktopApi(config, self.config_path)
        self.worker = _FakeMigrationWorker()
        self.api._worker = self.worker

    def tearDown(self) -> None:
        self.api._worker = None
        self.api._shutdown()
        self.tmp.cleanup()

    def _wait_for(self, migration_id: str) -> dict:
        deadline = time.monotonic() + 6
        status: dict = {}
        while time.monotonic() < deadline:
            status = self.api.migration_status(migration_id)
            if status.get("ok") and status.get("state") in ("done", "canceled", "error"):
                return status
            time.sleep(0.02)
        self.fail(f"迁移超时: {status}")

    def test_migrates_files_and_updates_config(self) -> None:
        result = self.api.migrate_log_dir(str(self.new_dir))
        self.assertTrue(result["ok"])
        status = self._wait_for(result["migration_id"])
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["progress"], 100)
        self.assertTrue((self.new_dir / "events-20260101.jsonl").is_file())
        self.assertTrue((self.new_dir / "scheduler-20260101.jsonl").is_file())
        self.assertFalse((self.old_dir / "events-20260101.jsonl").exists())
        self.assertEqual(self.worker.updated, self.new_dir)
        self.assertTrue(self.worker.paused)
        self.assertTrue(self.worker.resumed)
        self.assertEqual(
            load_config(self.config_path).logging.dir, str(self.new_dir)
        )

    def test_cancel_keeps_old_directory(self) -> None:
        for index in range(20):
            (self.old_dir / f"events-202601{index + 1:02d}.jsonl").write_text(
                '{"event":"x"}\n', encoding="utf-8"
            )
        result = self.api.migrate_log_dir(str(self.new_dir))
        self.assertTrue(result["ok"])
        time.sleep(0.12)
        self.assertTrue(
            self.api.cancel_log_migration(result["migration_id"])["ok"]
        )
        status = self._wait_for(result["migration_id"])
        self.assertEqual(status["state"], "canceled")
        self.assertTrue((self.old_dir / "events-20260101.jsonl").exists())
        self.assertEqual(
            load_config(self.config_path).logging.dir, str(self.old_dir)
        )
        self.assertTrue(self.worker.resumed)
        self.assertFalse((self.new_dir / "events-20260101.jsonl").exists())

    def test_jsonl_logger_reopen(self) -> None:
        first = (self.root / "first").resolve()
        second = (self.root / "second").resolve()
        logger = JsonlLogger(first, "run", "session")
        logger.log("one")
        logger.reopen(second)
        logger.log("two")
        self.assertIn('"event": "one"', next(first.glob("*.jsonl")).read_text("utf-8"))
        self.assertIn('"event": "two"', next(second.glob("*.jsonl")).read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
