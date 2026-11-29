from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError

from qqred.adapters.attempt_store import AttemptStore
from qqred.adapters.windows_tasks import build_task_xml
from qqred.app.coordinator import ObserveRunner
from qqred.config import Config, ScheduleConfig, SessionConfig
from qqred.domain.models import GrabStatus
from qqred.domain.schedule import SchedulePlan, parse_range
from qqred.webui.api import DesktopApi
from qqred.webui.scheduler import RunScheduler


class SchedulePlanTest(unittest.TestCase):
    MONDAY = date(2026, 11, 23)

    def test_parse_range_rejects_invalid(self) -> None:
        for text in ("12:00", "24:00-01:00", "12:61-13:00", "12:00-12:00", ""):
            with self.assertRaises(ValueError, msg=text):
                parse_range(text)
        cross = parse_range("23:30-07:30")
        self.assertTrue(cross.cross_midnight)
        self.assertEqual(cross.end_at(self.MONDAY).day, 24)

    def test_active_window_inside_day(self) -> None:
        plan = SchedulePlan([1], ["12:00-13:00", "19:30-21:00"])
        self.assertIsNotNone(plan.active_window(datetime(2026, 11, 23, 12, 30)))
        self.assertIsNotNone(plan.active_window(datetime(2026, 11, 23, 20, 0)))
        self.assertIsNone(plan.active_window(datetime(2026, 11, 23, 14, 0)))
        self.assertIsNone(plan.active_window(datetime(2026, 11, 24, 12, 30)))

    def test_cross_midnight_belongs_to_start_day(self) -> None:
        plan = SchedulePlan([1], ["23:30-07:30"])
        self.assertIsNotNone(plan.active_window(datetime(2026, 11, 23, 23, 45)))
        # 周二凌晨仍属于周一开始的区间。
        self.assertIsNotNone(plan.active_window(datetime(2026, 11, 24, 6, 0)))
        self.assertIsNone(plan.active_window(datetime(2026, 11, 24, 8, 0)))
        # 周二 23:45 不属于计划（周二未勾选）。
        self.assertIsNone(plan.active_window(datetime(2026, 11, 24, 23, 45)))

    def test_overlapping_ranges(self) -> None:
        plan = SchedulePlan([1], ["12:00-14:00", "13:00-15:00"])
        self.assertIsNotNone(plan.active_window(datetime(2026, 11, 23, 13, 30)))

    def test_next_window(self) -> None:
        plan = SchedulePlan([3], ["12:00-13:00"])
        following = plan.next_window(datetime(2026, 11, 23, 14, 0))
        self.assertIsNotNone(following)
        assert following is not None
        self.assertEqual(following.start, datetime(2026, 11, 25, 12, 0))
        self.assertEqual(plan.next_window(datetime(2026, 11, 23, 10, 0)).start,
                         datetime(2026, 11, 25, 12, 0))

    def test_describe(self) -> None:
        plan = SchedulePlan([1, 2, 3, 4, 5], ["12:00-13:00"])
        self.assertEqual(plan.describe(), "工作日 · 12:00-13:00")


class ScheduleConfigTest(unittest.TestCase):
    def test_normalizes_days_and_ranges(self) -> None:
        config = ScheduleConfig(
            days=[5, 1, 5], ranges=[" 12:00-13:00 ", "12:00-13:00", ""]
        )
        self.assertEqual(config.days, [1, 5])
        self.assertEqual(config.ranges, ["12:00-13:00"])

    def test_rejects_invalid_range(self) -> None:
        with self.assertRaises(ValidationError):
            ScheduleConfig(ranges=["25:00-26:00"])
        with self.assertRaises(ValidationError):
            ScheduleConfig(ranges=["12:00-13:0"])

    def test_rejects_invalid_day(self) -> None:
        with self.assertRaises(ValidationError):
            ScheduleConfig(days=[0, 1])
        with self.assertRaises(ValidationError):
            ScheduleConfig(days=[8])

    def test_allows_empty_selection(self) -> None:
        config = ScheduleConfig(enabled=True, days=[], ranges=[])
        self.assertTrue(config.enabled)
        self.assertEqual(config.days, [])


class TaskXmlTest(unittest.TestCase):
    def test_build_task_xml(self) -> None:
        exe = Path(r"C:\Program Files\Harvest & Co\Harvest.exe")
        xml_text = build_task_xml([1, 3], ["12:00-13:00", "23:30-07:30"], exe)
        self.assertIn("T12:00:00", xml_text)
        self.assertIn("T23:30:00", xml_text)
        self.assertIn("<Monday />", xml_text)
        self.assertIn("<Wednesday />", xml_text)
        self.assertNotIn("<Tuesday />", xml_text)
        self.assertIn("Harvest &amp; Co", xml_text)
        self.assertIn("<Arguments>--autostart</Arguments>", xml_text)

    def test_requires_days_and_ranges(self) -> None:
        exe = Path(r"C:\Harvest.exe")
        with self.assertRaises(ValueError):
            build_task_xml([], ["12:00-13:00"], exe)
        with self.assertRaises(ValueError):
            build_task_xml([1], [], exe)


class FakeApi:
    def __init__(self, config: Config, results: list[dict] | None = None) -> None:
        self.config = config
        self.running = False
        self.start_calls = 0
        self.stop_calls = 0
        self.results = list(results or [])
        self.lines: list[str] = []
        self.events: list[dict] = []
        self.log_events: list[tuple[str, dict]] = []

    def config_snapshot(self) -> Config:
        return self.config

    def runner_running(self) -> bool:
        return self.running

    def scheduler_start_run(self, config: Config) -> dict:
        self.start_calls += 1
        result = self.results.pop(0) if self.results else {"ok": True}
        if result.get("ok"):
            self.running = True
        return result

    def scheduler_stop_run(self) -> None:
        self.stop_calls += 1
        self.running = False

    def scheduler_report(self, text: str) -> None:
        self.lines.append(text)

    def scheduler_event(self, record: dict) -> None:
        self.events.append(record)

    def scheduler_log_event(self, event: str, **fields) -> None:
        self.log_events.append((event, fields))


def scheduled_config(**overrides) -> Config:
    values = {"enabled": True, "days": [1], "ranges": ["12:00-13:00"]}
    values.update(overrides)
    schedule = ScheduleConfig(**values)
    return Config(
        session=SessionConfig(window_mode="independent_windows"),
        schedule=schedule,
    )


class SchedulerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.monday = datetime(2026, 11, 23, 12, 30)
        self.after = datetime(2026, 11, 23, 13, 30)

    def test_starts_once_per_window(self) -> None:
        api = FakeApi(scheduled_config())
        scheduler = RunScheduler(api)
        snapshot = scheduler.tick(self.monday)
        self.assertEqual(api.start_calls, 1)
        self.assertEqual(snapshot["state"], "running")
        scheduler.tick(datetime(2026, 11, 23, 12, 31))
        self.assertEqual(api.start_calls, 1)
        self.assertEqual(snapshot["window"]["range"], "12:00-13:00")
        names = [event for event, _fields in api.log_events]
        self.assertIn("schedule_window_entered", names)
        self.assertIn("schedule_run_started", names)

    def test_keeps_running_by_default_after_window_end(self) -> None:
        api = FakeApi(scheduled_config())
        api.config.ui.config_apply_mode = "next_run"
        scheduler = RunScheduler(api)
        scheduler.tick(self.monday)
        snapshot = scheduler.tick(self.after)
        self.assertEqual(api.stop_calls, 0)
        self.assertTrue(api.running)
        self.assertEqual(snapshot["state"], "waiting")
        self.assertIsNotNone(snapshot["next"])

    def test_stop_manual_stops_run_at_window_end(self) -> None:
        api = FakeApi(scheduled_config(stop_manual=True))
        scheduler = RunScheduler(api)
        scheduler.tick(self.monday)
        snapshot = scheduler.tick(self.after)
        self.assertEqual(api.stop_calls, 1)
        self.assertFalse(api.running)
        self.assertEqual(snapshot["state"], "waiting")

    def test_stop_manual_keeps_run_started_outside_window(self) -> None:
        # 在时间段外手动启动的运行不属于“时间段结束”，不应被强制停止。
        api = FakeApi(scheduled_config(stop_manual=True))
        api.running = True
        scheduler = RunScheduler(api)
        snapshot = scheduler.tick(self.after)
        self.assertEqual(api.stop_calls, 0)
        self.assertTrue(api.running)
        self.assertEqual(snapshot["state"], "waiting")

    def test_next_run_keeps_committed_plan_until_window_end(self) -> None:
        api = FakeApi(scheduled_config())
        api.config.ui.config_apply_mode = "next_run"
        scheduler = RunScheduler(api)
        first = scheduler.tick(self.monday)
        self.assertEqual(first["window"]["range"], "12:00-13:00")
        api.config.schedule.ranges = ["12:00-14:00"]
        frozen = scheduler.tick(datetime(2026, 11, 23, 12, 31))
        self.assertEqual(frozen["window"]["range"], "12:00-13:00")
        adopted = scheduler.tick(datetime(2026, 11, 23, 13, 30))
        self.assertEqual(adopted["window"]["range"], "12:00-14:00")

    def test_immediate_applies_new_plan_to_current_window(self) -> None:
        api = FakeApi(scheduled_config())
        api.config.ui.config_apply_mode = "immediate"
        scheduler = RunScheduler(api)
        scheduler.tick(self.monday)
        api.config.schedule.ranges = ["12:00-14:00"]
        snapshot = scheduler.tick(datetime(2026, 11, 23, 12, 31))
        self.assertEqual(snapshot["window"]["range"], "12:00-14:00")

    def test_immediate_stops_auto_run_when_current_window_removed(self) -> None:
        api = FakeApi(scheduled_config())
        api.config.ui.config_apply_mode = "immediate"
        scheduler = RunScheduler(api)
        scheduler.tick(self.monday)
        api.config.schedule.ranges = ["14:00-15:00"]
        snapshot = scheduler.tick(datetime(2026, 11, 23, 12, 31))
        self.assertEqual(api.stop_calls, 1)
        self.assertFalse(api.running)
        self.assertEqual(snapshot["state"], "waiting")

    def test_does_not_stop_manual_run(self) -> None:
        api = FakeApi(scheduled_config())
        api.running = True
        scheduler = RunScheduler(api)
        snapshot = scheduler.tick(self.monday)
        self.assertEqual(api.start_calls, 0)
        self.assertEqual(snapshot["state"], "manual")
        api.running = False
        snapshot = scheduler.tick(datetime(2026, 11, 23, 12, 40))
        self.assertEqual(api.start_calls, 0)
        self.assertEqual(snapshot["state"], "finished")
        scheduler.tick(self.after)
        self.assertEqual(api.stop_calls, 0)

    def test_no_restart_after_scheduled_run_ends(self) -> None:
        api = FakeApi(scheduled_config())
        scheduler = RunScheduler(api)
        scheduler.tick(self.monday)
        api.running = False
        snapshot = scheduler.tick(datetime(2026, 11, 23, 12, 35))
        self.assertEqual(api.start_calls, 1)
        self.assertEqual(snapshot["state"], "finished")

    def test_retries_launching_qq(self) -> None:
        api = FakeApi(
            scheduled_config(), results=[{"ok": False, "code": "qq_launching"}]
        )
        scheduler = RunScheduler(api)
        first = scheduler.tick(self.monday)
        self.assertEqual(first["state"], "retry")
        scheduler.tick(datetime(2026, 11, 23, 12, 30, 4))
        self.assertEqual(api.start_calls, 1)
        scheduler.tick(datetime(2026, 11, 23, 12, 30, 9))
        self.assertEqual(api.start_calls, 2)
        self.assertEqual(api.results, [])

    def test_blocked_and_logged_once(self) -> None:
        api = FakeApi(
            scheduled_config(),
            results=[
                {"ok": False, "code": "group_windows_not_found", "error": "无群窗口"},
                {"ok": False, "code": "group_windows_not_found", "error": "无群窗口"},
            ],
        )
        scheduler = RunScheduler(api)
        first = scheduler.tick(self.monday)
        self.assertEqual(first["state"], "blocked")
        scheduler.tick(datetime(2026, 11, 23, 12, 30, 31))
        self.assertEqual(api.start_calls, 2)
        messages = [line for line in api.lines if "启动失败" in line]
        self.assertEqual(len(messages), 1)

    def test_disabled_keeps_run_by_default(self) -> None:
        api = FakeApi(scheduled_config())
        api.config.ui.config_apply_mode = "next_run"
        scheduler = RunScheduler(api)
        scheduler.tick(self.monday)
        api.config.schedule.enabled = False
        snapshot = scheduler.tick(datetime(2026, 11, 23, 12, 31))
        self.assertEqual(api.stop_calls, 0)
        self.assertEqual(snapshot["state"], "disabled")

    def test_invalid_plan_is_disabled(self) -> None:
        api = FakeApi(scheduled_config(ranges=[]))
        scheduler = RunScheduler(api)
        snapshot = scheduler.tick(self.monday)
        self.assertEqual(snapshot["state"], "disabled")
        self.assertEqual(api.start_calls, 0)

    def test_empty_plan_keeps_manual_run(self) -> None:
        # 启用计划但还没有时间段时，手动启动的运行不能被“强制停止”选项打断。
        api = FakeApi(scheduled_config(ranges=[], stop_manual=True))
        api.running = True
        scheduler = RunScheduler(api)
        snapshot = scheduler.tick(self.monday)
        self.assertEqual(api.stop_calls, 0)
        self.assertTrue(api.running)
        self.assertEqual(snapshot["state"], "disabled")


class ScheduleApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.config_path = Path(self.tmp.name) / "config.yaml"
        self.config = Config(
            session=SessionConfig(window_mode="independent_windows"),
            schedule=ScheduleConfig(
                enabled=True, days=[1, 2], ranges=["12:00-13:00"]
            ),
        )
        self.api = DesktopApi(self.config, self.config_path)

    def tearDown(self) -> None:
        self.api._shutdown()
        self.tmp.cleanup()

    def test_schedule_status_without_task_query(self) -> None:
        data = self.api.schedule_status()
        self.assertTrue(data["ok"])
        self.assertEqual(data["plan"]["days"], [1, 2])
        self.assertIn("12:00-13:00", data["plan"]["description"])
        self.assertFalse(data["task"]["checked"])
        self.assertIsNone(data["task"]["registered"])

    def test_state_includes_schedule_snapshot(self) -> None:
        state = self.api.poll(0, 0)["state"]
        self.assertIn("schedule", state)
        self.assertEqual(state["schedule"]["state"], "disabled")

    def test_scheduler_log_event_writes_jsonl(self) -> None:
        self.api.scheduler_log_event(
            "schedule_window_entered", range="12:00-13:00"
        )
        files = list((Path(self.tmp.name) / "data").glob("events-*.jsonl"))
        self.assertEqual(len(files), 1)
        content = files[0].read_text(encoding="utf-8")
        self.assertIn('"run_id": "scheduler"', content)
        self.assertIn("schedule_window_entered", content)


class AttemptStatsV3Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "attempts.sqlite3"
        self.store = AttemptStore(self.path)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_scan_count_and_duration(self) -> None:
        self.store.start_run(
            "r1", "automatic", started_at=datetime(2026, 11, 27, 10, 0, 0)
        )
        self.store.increment_scan("r1", 3)
        self.store.finish_run(
            "r1", "completed", finished_at=datetime(2026, 11, 27, 10, 2, 0)
        )
        single = self.store.stats("r1")["summary"]
        self.assertEqual(single["scan_count"], 3)
        self.assertEqual(single["duration_seconds"], 120)

        self.store.start_run(
            "r2", "automatic", started_at=datetime(2026, 11, 27, 11, 0, 0)
        )
        self.store.increment_scan("r2", 2)
        self.store.finish_run(
            "r2", "completed", finished_at=datetime(2026, 11, 27, 11, 0, 30)
        )
        total = self.store.stats()["summary"]
        self.assertEqual(total["scan_count"], 5)
        self.assertEqual(total["duration_seconds"], 150)

    def test_scan_column_migrates_from_v2(self) -> None:
        self.store.close()
        import sqlite3

        connection = sqlite3.connect(self.path)
        connection.execute("DROP TABLE runs")
        connection.execute(
            "CREATE TABLE runs (run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL,"
            " finished_at TEXT, mode TEXT NOT NULL, status TEXT)"
        )
        connection.execute("PRAGMA user_version = 2")
        connection.commit()
        connection.close()

        store = AttemptStore(self.path)
        columns = {
            row["name"]
            for row in store.connection.execute("PRAGMA table_info(runs)")
        }
        self.assertIn("scan_count", columns)
        store.close()
        self.store = AttemptStore(self.path)

    def test_self_packet_rows_are_excluded_from_stats(self) -> None:
        self.store.start("k1", "r1", group_name="测试群")
        self.store.finish("k1", GrabStatus.SUCCESS, amount=Decimal("0.01"))
        self.store.start("k2", "r2", group_name="测试群")
        self.store.finish("k2", GrabStatus.SELF_PACKET, error="self_packet_detail")
        self.store.start("k3", "r3", group_name="只有自己红包的群")
        self.store.finish("k3", GrabStatus.SELF_PACKET, error="self_packet_detail")

        stats = self.store.stats()
        self.assertEqual(stats["summary"]["attempt_count"], 1)
        self.assertEqual(stats["summary"]["success_count"], 1)
        self.assertEqual(stats["summary"]["other_count"], 0)
        self.assertEqual([group["group_name"] for group in stats["groups"]], ["测试群"])
        self.assertEqual(stats["groups"][0]["attempt_count"], 1)


class StatsApiV3Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        config = Config(session=SessionConfig(window_mode="independent_windows"))
        self.api = DesktopApi(config, self.root / "config.yaml")
        self.store = AttemptStore(self.root / "data" / "attempts.sqlite3")
        self.store.start_run(
            "run-a", "automatic", started_at=datetime(2026, 11, 27, 9, 0, 0)
        )
        self.store.increment_scan("run-a", 4)
        self.store.finish_run(
            "run-a", "completed", finished_at=datetime(2026, 11, 27, 9, 1, 0)
        )

    def tearDown(self) -> None:
        self.store.close()
        self.api._shutdown()
        self.tmp.cleanup()

    def test_stats_exposes_scan_count_and_duration(self) -> None:
        data = self.api.stats("all")
        self.assertTrue(data["ok"])
        self.assertEqual(data["summary"]["scan_count"], 4)
        self.assertEqual(data["summary"]["duration_seconds"], 60)


class RunnerPauseTest(unittest.TestCase):
    def test_pause_blocks_until_resume(self) -> None:
        runner = ObserveRunner.__new__(ObserveRunner)
        runner._stop = threading.Event()
        runner._resume = threading.Event()
        runner._resume.set()
        runner._paused = threading.Event()
        runner.pause()
        thread = threading.Thread(target=runner._checkpoint, daemon=True)
        thread.start()
        self.assertTrue(runner.wait_paused(1))
        self.assertTrue(thread.is_alive())
        runner.resume()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertFalse(runner._paused.is_set())


if __name__ == "__main__":
    unittest.main()
