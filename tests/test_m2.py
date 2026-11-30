from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from qqred.adapters.attempt_store import AttemptStore
from qqred.adapters.jsonl_log import JsonlLogger
from qqred.adapters.uia_action import classify_result, parse_amount
from qqred.adapters.window import WindowInfo
from qqred.app.grab import GrabRunner
from qqred.config import Config, SessionConfig
from qqred.domain.models import (
    Candidate,
    CardState,
    CardType,
    GrabResult,
    GrabStatus,
    HealthReport,
    ScanResult,
)
from qqred.domain.policy import ActionBudget, in_quiet_hours


class ResultParsingTest(unittest.TestCase):
    def test_parse_amount(self) -> None:
        self.assertEqual(parse_amount("0.01"), Decimal("0.01"))
        self.assertEqual(parse_amount("¥ 1.23"), Decimal("1.23"))
        self.assertIsNone(parse_amount("无金额"))

    def test_classify_success(self) -> None:
        self.assertEqual(
            classify_result("已存入手机QQ钱包余额"), GrabStatus.SUCCESS
        )

    def test_classify_finished(self) -> None:
        self.assertEqual(
            classify_result("手慢了，红包已被领完"), GrabStatus.FINISHED
        )

    def test_classify_finished_lucky_variants(self) -> None:
        """拼手气红包的“抢光/抢完/派完/领完啦”必须归为已领完，不能落到 unknown。"""
        for text in (
            "红包已被抢完",
            "红包已被抢光",
            "手慢了，红包派完了",
            "来晚了，红包派完了",
            "该红包已抢光",
            "红包领完了",
            # 2026-11-30 实测的真实措辞
            "来晚一步，领完啦",
            "领完啦",
            "拉毗已称帝 | 发的拼手气红包 | 来晚一步，领完啦 | 查看领取详情",
        ):
            self.assertEqual(
                classify_result(text), GrabStatus.FINISHED, text
            )

    def test_classify_already_taken(self) -> None:
        self.assertEqual(classify_result("已被领取"), GrabStatus.ALREADY_TAKEN)
        self.assertEqual(classify_result("已领取"), GrabStatus.ALREADY_TAKEN)

    def test_classify_expired(self) -> None:
        self.assertEqual(classify_result("该红包已过期"), GrabStatus.EXPIRED)

    def test_classify_unknown(self) -> None:
        self.assertEqual(classify_result("恭喜发财"), GrabStatus.UNKNOWN)


class ReadResultDiagnosticsTest(unittest.TestCase):
    """结果诊断字段用于区分“文案未覆盖”和“读到了错误的弹窗”。"""

    class _Node:
        def __init__(
            self,
            class_name: str = "",
            name: str = "",
            control_type: str = "TextControl",
            children=(),
        ) -> None:
            self.ClassName = class_name
            self.Name = name
            self.ControlTypeName = control_type
            self._children = list(children)

        def GetChildren(self):
            return list(self._children)

    def _action(self):
        from qqred.adapters.uia_action import UiaAction

        return UiaAction(Config(session=SessionConfig(window_title="测试群")))

    def test_records_missing_fields_and_text_count(self) -> None:
        popup = self._Node(
            "q-popup__main",
            control_type="PaneControl",
            children=[
                self._Node(name="红包已被抢完"),
                self._Node(name="查看记录", control_type="ButtonControl"),
            ],
        )
        result = self._action().read_result(popup, timeout_ms=1)
        self.assertEqual(result.popup_class, "q-popup__main")
        self.assertFalse(result.has_price)
        self.assertFalse(result.has_status)
        self.assertEqual(result.text_count, 2)
        self.assertEqual(result.status, GrabStatus.FINISHED)
        self.assertEqual(result.raw_text, "红包已被抢完 | 查看记录")

    def test_unrelated_popup_text_stays_unknown(self) -> None:
        popup = self._Node(
            "q-popup__main",
            control_type="PaneControl",
            children=[
                self._Node(name="恭喜发财"),
                self._Node(name="查看记录", control_type="ButtonControl"),
            ],
        )
        result = self._action().read_result(popup, timeout_ms=1)
        self.assertEqual(result.status, GrabStatus.UNKNOWN)
        self.assertEqual(result.text_count, 2)

    def test_detail_view_detected_after_animation_settles(self) -> None:
        """弹窗先出现、详情容器稍后渲染；就绪等待必须把它认出来。"""
        container = self._Node(
            "container",
            control_type="PaneControl",
            children=[self._Node("detail-container", control_type="PaneControl")],
        )

        class LateDetailPopup(self._Node):
            def __init__(self, child) -> None:
                super().__init__(
                    "send-lucky-money-dialog", control_type="PaneControl"
                )
                self._child = child
                self.calls = 0

            def GetChildren(self):
                self.calls += 1
                if self.calls < 2:
                    return []
                return [self._child]

        result = self._action().read_result(
            LateDetailPopup(container), timeout_ms=600
        )
        self.assertTrue(result.detail_view)
        self.assertEqual(result.status, GrabStatus.SELF_PACKET)

    def test_records_present_fields(self) -> None:
        price = self._Node(
            "price",
            control_type="PaneControl",
            children=[self._Node(name="0.02")],
        )
        status = self._Node("save-word", name="已存入零钱")
        popup = self._Node(
            "send-lucky-money-dialog",
            control_type="PaneControl",
            children=[price, status],
        )
        result = self._action().read_result(popup, timeout_ms=1)
        self.assertEqual(result.popup_class, "send-lucky-money-dialog")
        self.assertTrue(result.has_price)
        self.assertTrue(result.has_status)
        self.assertEqual(result.amount, Decimal("0.02"))
        self.assertEqual(result.status, GrabStatus.SUCCESS)

    def test_failure_popup_returns_before_ready_timeout(self) -> None:
        """失败弹窗没有字段，命中已知文案应立即返回，不等满就绪超时。"""
        popup = self._Node(
            "send-lucky-money-dialog q-popup__main fade-inside-enter-active",
            control_type="PaneControl",
            children=[
                self._Node(name="拉毗已称帝"),
                self._Node(name="发的拼手气红包"),
                self._Node(name="来晚一步，领完啦"),
                self._Node(name="查看领取详情", control_type="ButtonControl"),
            ],
        )
        started = time.monotonic()
        result = self._action().read_result(popup, timeout_ms=600)
        elapsed = time.monotonic() - started
        self.assertEqual(result.status, GrabStatus.FINISHED)
        self.assertLess(elapsed, 0.3, f"应在首个文本轮次返回，实际 {elapsed:.2f}s")
        self.assertEqual(result.text_count, 4)

    def test_detail_view_returns_without_waiting(self) -> None:
        popup = self._Node(
            "send-lucky-money-dialog",
            control_type="PaneControl",
            children=[
                self._Node(
                    "container",
                    control_type="PaneControl",
                    children=[self._Node("detail-container", control_type="PaneControl")],
                )
            ],
        )
        started = time.monotonic()
        result = self._action().read_result(popup, timeout_ms=5000)
        self.assertLess(time.monotonic() - started, 0.5, "详情页应立即返回")
        self.assertTrue(result.detail_view)
        self.assertEqual(result.status, GrabStatus.SELF_PACKET)
        self.assertIsNone(result.amount)

    def test_detail_view_detected_by_title_during_animation(self) -> None:
        popup = self._Node(
            "send-lucky-money-dialog",
            control_type="PaneControl",
            children=[
                self._Node(
                    "container",
                    control_type="PaneControl",
                    children=[self._Node(name="领取详情")],
                )
            ],
        )
        result = self._action().read_result(popup, timeout_ms=5000)
        self.assertTrue(result.detail_view)

    def test_claim_dialog_detail_link_is_not_detail_view(self) -> None:
        price = self._Node("price", control_type="PaneControl", children=[self._Node(name="0.02")])
        status = self._Node("save-word", name="已存入零钱")
        popup = self._Node(
            "send-lucky-money-dialog",
            control_type="PaneControl",
            children=[
                self._Node(
                    "container",
                    control_type="PaneControl",
                    children=[price, status, self._Node(name="查看领取详情")],
                )
            ],
        )
        result = self._action().read_result(popup, timeout_ms=1)
        self.assertFalse(result.detail_view)
        self.assertEqual(result.status, GrabStatus.SUCCESS)


class SelfPacketDetailTest(unittest.TestCase):
    def _runner(self, action: FakeAction, store: FakeStore, logger: FakeLogger):
        config = Config(session=SessionConfig(window_title="测试群"))
        return GrabRunner(config, FakePerception(), action, store, logger)

    def _action(self, close_ok: bool) -> FakeAction:
        action = FakeAction()
        action.result = GrabResult(
            status=GrabStatus.SELF_PACKET,
            amount=None,
            raw_text=None,
            latency_ms=0,
            popup_class="send-lucky-money-dialog q-popup__main",
            detail_view=True,
        )
        action.close = lambda window, popup, wait=True: close_ok  # type: ignore[method-assign]
        return action

    def test_detail_view_closes_and_continues(self) -> None:
        logger = FakeLogger()
        store = FakeStore()
        runner = self._runner(self._action(close_ok=True), store, logger)
        self.assertTrue(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(store.finished[0][1], GrabStatus.SELF_PACKET)
        self.assertEqual(store.finished[0][2]["error"], "self_packet_detail")
        self.assertIsNone(store.finished[0][2]["amount"])
        self.assertIn("grab_detail_view", [event for event, _ in logger.events])

    def test_detail_close_failure_pauses(self) -> None:
        logger = FakeLogger()
        store = FakeStore()
        runner = self._runner(self._action(close_ok=False), store, logger)
        self.assertFalse(runner.grab(WINDOW, make_candidate()))
        event = dict(logger.events)["grab_detail_view"]
        self.assertFalse(event["closed"])
        self.assertEqual(store.finished[0][1], GrabStatus.SELF_PACKET)
        self.assertEqual(runner.last_block_reason, "detail_close_failed")


class CardStateGroundTruthTest(unittest.TestCase):
    """弹窗文案读不懂时，用点击后的卡片状态定性，避免误判成 unknown。"""

    def _runner(self, action: FakeAction, store: FakeStore, logger: FakeLogger):
        config = Config(session=SessionConfig(window_title="测试群"))
        return GrabRunner(config, FakePerception(), action, store, logger)

    def _unknown_action(self, state: CardState | None) -> FakeAction:
        action = FakeAction()
        action.result = GrabResult(
            status=GrabStatus.UNKNOWN,
            amount=None,
            raw_text="恭喜发财 | 查看记录",
            latency_ms=0,
            popup_class="send-lucky-money-dialog q-popup__main",
            text_count=2,
        )
        action.state = state
        return action

    def test_finished_card_turns_unknown_into_continue(self) -> None:
        """2026-11-30 14:07 事件回放：弹窗无 price/save-word（4 个文本节点、
        入场动画中），旧逻辑判 unknown 并结束运行；卡片状态为“已被领完”时
        应记 finished 并继续。"""
        store = FakeStore()
        logger = FakeLogger()
        runner = self._runner(
            self._unknown_action(CardState.FINISHED), store, logger
        )
        self.assertTrue(runner.grab(WINDOW, make_candidate()))
        self.assertIsNone(runner.last_block_reason)
        self.assertEqual(store.finished[0][1], GrabStatus.FINISHED)
        self.assertEqual(store.finished[0][2]["error"], "card_state_finished")
        event = dict(logger.events)["grab_result"]
        self.assertEqual(event["status"], "unknown")
        self.assertEqual(event["final_status"], "finished")
        self.assertEqual(event["card_state"], "finished")
        for key in ("invoke_ms", "popup_ms", "read_ms"):
            self.assertIn(key, event)

    def test_unopened_card_keeps_blocking(self) -> None:
        store = FakeStore()
        runner = self._runner(
            self._unknown_action(CardState.UNOPENED), store, FakeLogger()
        )
        self.assertFalse(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(runner.last_block_reason, "unknown_unresolved")
        self.assertEqual(store.finished[0][1], GrabStatus.UNKNOWN)

    def test_missing_popup_with_finished_card_continues(self) -> None:
        action = FakeAction()
        action.wait_result = lambda window, timeout_ms: None  # type: ignore[method-assign]
        action.state = CardState.FINISHED
        store = FakeStore()
        runner = self._runner(action, store, FakeLogger())
        self.assertTrue(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(store.finished[0][1], GrabStatus.FINISHED)
        self.assertEqual(store.finished[0][2]["error"], "card_state_finished")

    def test_missing_popup_with_opened_card_blocks_for_amount(self) -> None:
        action = FakeAction()
        action.wait_result = lambda window, timeout_ms: None  # type: ignore[method-assign]
        action.state = CardState.OPENED
        store = FakeStore()
        runner = self._runner(action, store, FakeLogger())
        self.assertFalse(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(store.finished[0][1], GrabStatus.UNKNOWN)
        self.assertEqual(runner.last_block_reason, "result_timeout_but_opened")


class DeferredCloseTest(unittest.TestCase):
    """关闭弹窗只发动作、不等消失；下一次动作前兜底确认。"""

    def _runner(self, action: FakeAction):
        config = Config(session=SessionConfig(window_title="测试群"))
        return GrabRunner(
            config, FakePerception(), action, FakeStore(), FakeLogger()
        )

    def test_success_defers_close(self) -> None:
        action = FakeAction()
        runner = self._runner(action)
        self.assertTrue(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(action.close_calls, [False], "领取路径不应等待弹窗消失")
        self.assertIsNotNone(runner._pending_close)

    def test_flush_skips_close_when_popup_gone(self) -> None:
        action = FakeAction()
        runner = self._runner(action)
        self.assertTrue(runner.grab(WINDOW, make_candidate()))
        action.popup_present = False
        self.assertTrue(runner.flush_pending_close())
        self.assertEqual(action.close_calls, [False], "弹窗已消失时不应重复关闭")
        self.assertIsNone(runner._pending_close)

    def test_flush_recloses_when_popup_remains(self) -> None:
        action = FakeAction()
        runner = self._runner(action)
        self.assertTrue(runner.grab(WINDOW, make_candidate()))
        action.popup_present = True
        self.assertTrue(runner.flush_pending_close())
        self.assertEqual(action.close_calls, [False, True])
        self.assertIsNone(runner._pending_close)

    def test_stuck_popup_blocks_actions(self) -> None:
        action = FakeAction()
        action.popup_present = True
        action.close = lambda window, popup, wait=True: False  # type: ignore[method-assign]
        runner = self._runner(action)
        runner._pending_close = (WINDOW, object())
        self.assertFalse(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(runner.last_block_reason, "popup_stuck")
        self.assertEqual(action.invokes, 0, "弹窗关不掉时不得发点击")


class SlowRendererTest(unittest.TestCase):
    """Invoke 明显超出基线时记警告，但流程继续。"""

    def test_slow_invoke_logs_warning(self) -> None:
        action = FakeAction()
        logger = FakeLogger()
        config = Config(session=SessionConfig(window_title="测试群"))
        runner = GrabRunner(
            config, FakePerception(), action, FakeStore(), logger
        )
        with mock.patch("qqred.app.grab.SLOW_INVOKE_MS", 0):
            self.assertTrue(runner.grab(WINDOW, make_candidate()))
        events = [event for event, _ in logger.events]
        self.assertIn("renderer_slow", events)
        payload = dict(logger.events)["renderer_slow"]
        self.assertIn("invoke_ms", payload)
        self.assertEqual(payload["threshold_ms"], 0)
        self.assertEqual(action.invokes, 1)


class ActionBlockTest(unittest.TestCase):
    """领取结果不明确时只停止发动作，运行不结束，状态明确后自动恢复。"""

    class _GrabRunner:
        def __init__(self) -> None:
            self.last_block_reason = "unknown_unresolved"
            self.store = FakeStore()
            self.flushed = 0

        def flush_pending_close(self) -> bool:
            self.flushed += 1
            return True

    def _runner(self, logger: FakeLogger):
        from qqred.app.coordinator import ObserveRunner

        config = Config(session=SessionConfig(window_title="测试群"))
        runner = ObserveRunner(config, FakePerception(), logger, "run")
        runner.grab_runner = self._GrabRunner()  # type: ignore[assignment]
        return runner

    def test_block_then_resolve_by_card_state(self) -> None:
        logger = FakeLogger()
        runner = self._runner(logger)
        candidate = make_candidate()
        runner._block_actions(candidate)
        self.assertEqual(runner._actions_blocked, "unknown_unresolved")
        self.assertIn("run_degraded", [event for event, _ in logger.events])

        resolved = replace(candidate, state=CardState.FINISHED)
        scan = ScanResult(
            candidates=[resolved],
            rows=1,
            visible_rows=1,
            viewport=(0, 0, 10, 10),
            at_bottom=True,
            elapsed_ms=1.0,
        )
        runner._resolve_blocked(scan)
        self.assertIsNone(runner._actions_blocked)
        self.assertIn(
            "action_block_resolved", [event for event, _ in logger.events]
        )
        finished = runner.grab_runner.store.finished
        self.assertEqual(finished[0][1], GrabStatus.FINISHED)
        self.assertEqual(finished[0][2]["error"], "resolved_by_card_state")

    def test_block_survives_unresolved_scan(self) -> None:
        logger = FakeLogger()
        runner = self._runner(logger)
        candidate = make_candidate()
        runner._block_actions(candidate)
        scan = ScanResult(
            candidates=[candidate],
            rows=1,
            visible_rows=1,
            viewport=(0, 0, 10, 10),
            at_bottom=True,
            elapsed_ms=1.0,
        )
        runner._resolve_blocked(scan)
        self.assertEqual(runner._actions_blocked, "unknown_unresolved")


class AttemptStoreTest(unittest.TestCase):
    def test_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AttemptStore(Path(tmp) / "attempts.sqlite3")
            try:
                store.start("key-1", "row-1")
                self.assertTrue(store.has_attempt("key-1"))
                store.mark_input_issued("key-1")
                store.finish(
                    "key-1", GrabStatus.SUCCESS, amount=Decimal("0.01")
                )
                record = store.get("key-1")
                self.assertIsNotNone(record)
                assert record is not None
                self.assertTrue(record.input_issued)
                self.assertEqual(record.status, GrabStatus.SUCCESS.value)
                self.assertEqual(record.amount, "0.01")
            finally:
                store.close()

    def test_pending_attempt_becomes_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AttemptStore(Path(tmp) / "attempts.sqlite3")
            try:
                store.start("key-2", "row-2")
                store.mark_input_issued("key-2")
                recovered = store.mark_pending_unknown()
                self.assertEqual(recovered, 1)
                record = store.get("key-2")
                assert record is not None
                self.assertEqual(record.status, GrabStatus.UNKNOWN.value)
                self.assertEqual(record.error, "recovered_pending")
                self.assertEqual(store.count_status(GrabStatus.UNKNOWN), 1)
            finally:
                store.close()

    def test_run_and_group_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AttemptStore(Path(tmp) / "attempts.sqlite3")
            try:
                store.start_run(
                    "run-1", "automatic", started_at=datetime(2026, 1, 1, 10, 0)
                )
                store.start(
                    "k1", "r1", run_id="run-1", group_name="群A", account="me"
                )
                store.finish("k1", GrabStatus.SUCCESS, amount=Decimal("0.01"))
                store.start(
                    "k2", "r2", run_id="run-1", group_name="群B", account="me"
                )
                store.finish("k2", GrabStatus.FINISHED)
                store.finish_run("run-1", "success")

                store.start_run(
                    "run-2", "automatic", started_at=datetime(2026, 1, 1, 11, 0)
                )
                store.start(
                    "k3", "r3", run_id="run-2", group_name="群A", account="me"
                )
                store.finish("k3", GrabStatus.SUCCESS, amount=Decimal("0.02"))

                current = store.stats(run_id="run-1")
                self.assertEqual(current["summary"]["attempt_count"], 2)
                self.assertEqual(current["summary"]["success_count"], 1)
                self.assertEqual(current["summary"]["amount"], "0.01")
                by_name = {
                    group["group_name"]: group for group in current["groups"]
                }
                self.assertEqual(by_name["群A"]["success_count"], 1)
                self.assertEqual(by_name["群A"]["attempt_count"], 1)
                self.assertEqual(by_name["群B"]["success_count"], 0)
                self.assertEqual(by_name["群B"]["attempt_count"], 1)

                overall = store.stats()
                self.assertEqual(overall["summary"]["attempt_count"], 3)
                self.assertEqual(overall["summary"]["success_count"], 2)
                self.assertEqual(overall["summary"]["amount"], "0.03")
                self.assertEqual(store.latest_run_id(), "run-2")
                self.assertEqual(store.get_run("run-1")["status"], "success")
            finally:
                store.close()

    def test_v1_schema_is_archived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "attempts.sqlite3"
            connection = sqlite3.connect(path)
            connection.execute(
                """
                CREATE TABLE attempts (
                    message_key TEXT PRIMARY KEY,
                    message_row_id TEXT,
                    started_at TEXT NOT NULL,
                    input_issued INTEGER NOT NULL DEFAULT 0,
                    status TEXT,
                    amount TEXT,
                    error TEXT
                )
                """
            )
            connection.execute(
                """
                INSERT INTO attempts
                    (message_key, message_row_id, started_at, input_issued,
                     status, amount, error)
                VALUES ('old', 'row', '2026-01-01T00:00:00', 1,
                        'success', '0.01', NULL)
                """
            )
            connection.commit()
            connection.close()

            store = AttemptStore(path)
            try:
                self.assertFalse(store.has_attempt("old"))
                tables = {
                    row["name"]
                    for row in store.connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                self.assertIn("attempts_legacy_v1", tables)
                self.assertEqual(store.stats()["summary"]["attempt_count"], 0)
            finally:
                store.close()


class QuietHoursTest(unittest.TestCase):
    def test_overnight_range(self) -> None:
        self.assertTrue(
            in_quiet_hours(datetime(2026, 1, 1, 23, 45), ["23:30-07:30"])
        )
        self.assertTrue(
            in_quiet_hours(datetime(2026, 1, 1, 6, 0), ["23:30-07:30"])
        )
        self.assertFalse(
            in_quiet_hours(datetime(2026, 1, 1, 12, 0), ["23:30-07:30"])
        )

    def test_daytime_range(self) -> None:
        self.assertTrue(
            in_quiet_hours(datetime(2026, 1, 1, 9, 0), ["08:00-10:00"])
        )
        self.assertFalse(
            in_quiet_hours(datetime(2026, 1, 1, 10, 0), ["08:00-10:00"])
        )


class ActionBudgetTest(unittest.TestCase):
    def test_cooldown_and_hourly_limit(self) -> None:
        budget = ActionBudget(
            max_per_hour=2, cooldown_seconds=3, quiet_hours=[]
        )
        start = datetime(2026, 1, 1, 12, 0, 0)
        self.assertIsNone(budget.check(start))
        budget.record(start)
        self.assertEqual(
            budget.check(start + timedelta(seconds=1)), "cooldown"
        )
        self.assertIsNone(budget.check(start + timedelta(seconds=4)))
        budget.record(start + timedelta(seconds=4))
        self.assertEqual(
            budget.check(start + timedelta(seconds=8)), "hourly_limit"
        )

    def test_zero_max_means_unlimited(self) -> None:
        budget = ActionBudget(
            max_per_hour=0, cooldown_seconds=0, quiet_hours=[]
        )
        start = datetime(2026, 1, 1, 12, 0, 0)
        for index in range(50):
            moment = start + timedelta(seconds=index)
            self.assertIsNone(budget.check(moment))
            budget.record(moment)

    def test_daily_limit(self) -> None:
        budget = ActionBudget(
            max_per_hour=0, cooldown_seconds=0, quiet_hours=[], max_per_day=2
        )
        start = datetime(2026, 1, 1, 12, 0, 0)
        budget.record(start)
        budget.record(start + timedelta(seconds=10))
        self.assertEqual(
            budget.check(start + timedelta(seconds=20)), "daily_limit"
        )
        self.assertIsNone(budget.check(start + timedelta(seconds=86401)))

    def test_quiet_hours_block(self) -> None:
        budget = ActionBudget(
            max_per_hour=10, cooldown_seconds=0, quiet_hours=["23:30-07:30"]
        )
        self.assertEqual(
            budget.check(datetime(2026, 1, 1, 23, 45)), "quiet_hours"
        )
        self.assertIsNone(budget.check(datetime(2026, 1, 1, 12, 0)))


WINDOW = WindowInfo(
    pid=1, hwnd=2, title="测试群", class_name="Chrome_WidgetWin_1",
    rect=(0, 0, 100, 100), control=None,
)


def make_candidate(message_key: str = "key-1") -> Candidate:
    now = datetime(2026, 11, 24, 23, 0, 0)
    return Candidate(
        session_id="test-group",
        account_scope="primary",
        message_key=message_key,
        message_row_id="row-1",
        row_index=14,
        row_count=15,
        sender="tester",
        time_text=None,
        card_text="普通红包,恭喜发财",
        title="恭喜发财",
        state=CardState.UNOPENED,
        card_type=CardType.NORMAL,
        confidence=1.0,
        identity_stable=True,
        bbox=(0, 0, 10, 10),
        first_seen=now,
        last_seen=now,
        adapter="windows_uia",
        adapter_version="test",
    )


class FakeLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.failed = False
        self.path = Path("unused.jsonl")

    def log(self, event: str, **fields) -> None:
        self.events.append((event, fields))


class FakeStore:
    def __init__(self, fail_on: set[str] | None = None) -> None:
        self.fail_on = fail_on or set()
        self.finished: list[tuple[str, GrabStatus, dict]] = []

    def has_attempt(self, message_key: str) -> bool:
        return False

    def start(
        self, message_key: str, message_row_id: str | None, **kwargs
    ) -> None:
        if "start" in self.fail_on:
            raise sqlite3.OperationalError("disk I/O error")

    def mark_input_issued(self, message_key: str) -> None:
        if "mark_input_issued" in self.fail_on:
            raise sqlite3.OperationalError("disk I/O error")

    def finish(self, message_key: str, status: GrabStatus, **kwargs) -> None:
        if "finish" in self.fail_on:
            raise sqlite3.OperationalError("disk I/O error")
        self.finished.append((message_key, status, kwargs))


class FakePerception:
    def ensure_focus(self, window: WindowInfo, force: bool = True) -> WindowInfo:
        return window


class FakeAction:
    def __init__(self) -> None:
        self.invokes = 0
        self.state: CardState | None = None
        self.popup_present = False
        self.close_calls: list[bool] = []
        self.result = GrabResult(
            status=GrabStatus.SUCCESS,
            amount=Decimal("0.01"),
            raw_text="已存入手机QQ钱包余额",
            latency_ms=0,
        )

    def invoke(self, window: WindowInfo, candidate: Candidate) -> None:
        self.invokes += 1

    def wait_result(self, window: WindowInfo, timeout_ms: int):
        return object()

    def read_result(self, popup, timeout_ms: int) -> GrabResult:
        return self.result

    def card_state(self, window: WindowInfo, candidate: Candidate):
        return self.state

    def find_popup(self, window: WindowInfo, allow_full: bool = True):
        return object() if self.popup_present else None

    def close(self, window: WindowInfo, popup, wait: bool = True) -> bool:
        self.close_calls.append(wait)
        return True


class PopupSearchTest(unittest.TestCase):
    """弹窗搜索作用域：结果弹窗挂在主题根下，而不是聊天容器内部。"""

    class _Node:
        def __init__(self, class_name: str = "", children=(), parent=None) -> None:
            self.ClassName = class_name
            self.Name = ""
            self.ControlTypeName = "GroupControl"
            self._children = list(children)
            self._parent = parent
            for child in self._children:
                child._parent = self

        def GetChildren(self):
            return list(self._children)

        def GetParentControl(self):
            return self._parent

    def _action(self):
        from qqred.adapters.uia_action import UiaAction

        return UiaAction(Config(session=SessionConfig(window_title="测试群")))

    def test_overlay_scope_resolves_theme_root(self) -> None:
        theme = self._Node("q-theme-tokens-dark acrylic")
        wrapper = self._Node("", parent=theme)
        chat = self._Node("chat-container", parent=wrapper)
        area = self._Node("chat-msg-area__vlist", parent=chat)
        action = self._action()
        action.cache.remember_containers(WINDOW.hwnd, area, None)
        self.assertIs(action._overlay_scope(WINDOW), theme)

    def test_scoped_search_finds_popup_under_theme_root(self) -> None:
        popup = self._Node("send-lucky-money-dialog q-popup__main")
        q_popup = self._Node("q-popup", [popup])
        wrapper = self._Node("", [q_popup])
        theme = self._Node("q-theme-tokens-dark", [wrapper])
        action = self._action()
        action.cache.remember_overlay(WINDOW.hwnd, theme)
        # allow_full=False 时不应触碰 window.control（这里为 None）
        self.assertIs(action.find_popup(WINDOW, allow_full=False), popup)

    def test_wait_result_skips_full_search_during_early_polls(self) -> None:
        action = self._action()
        action._overlay_scope = lambda window: object()  # type: ignore[method-assign]
        calls: list[bool] = []
        action.find_popup = lambda window, allow_full=True: (  # type: ignore[method-assign]
            calls.append(allow_full) or None
        )
        self.assertIsNone(action.wait_result(WINDOW, 200))
        self.assertTrue(calls)
        self.assertNotIn(True, calls, "宿主存在时早期轮询不应触发全窗搜索")

    def test_wait_result_falls_back_when_host_missing(self) -> None:
        action = self._action()
        action._overlay_scope = lambda window: None  # type: ignore[method-assign]
        calls: list[bool] = []
        action.find_popup = lambda window, allow_full=True: (  # type: ignore[method-assign]
            calls.append(allow_full) or None
        )
        self.assertIsNone(action.wait_result(WINDOW, 120))
        self.assertIn(True, calls, "宿主缺失时应立即做全窗兜底")


class AuditFailureTest(unittest.TestCase):
    def _runner(self, store: FakeStore, action: FakeAction, logger: FakeLogger):
        config = Config(session=SessionConfig(window_title="测试群"))
        return GrabRunner(config, FakePerception(), action, store, logger)

    def test_store_start_failure_blocks_input(self) -> None:
        action = FakeAction()
        logger = FakeLogger()
        store = FakeStore(fail_on={"start"})
        runner = self._runner(store, action, logger)
        self.assertFalse(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(action.invokes, 0)
        self.assertIn("store_failed", [event for event, _ in logger.events])

    def test_input_marker_failure_blocks_input(self) -> None:
        action = FakeAction()
        store = FakeStore(fail_on={"mark_input_issued"})
        runner = self._runner(store, action, FakeLogger())
        self.assertFalse(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(action.invokes, 0)
        self.assertEqual(len(store.finished), 1)
        self.assertEqual(store.finished[0][1], GrabStatus.UNKNOWN)
        self.assertEqual(
            store.finished[0][2]["error"], "audit_failed_before_input"
        )

    def test_finish_failure_pauses_after_invoke(self) -> None:
        action = FakeAction()
        logger = FakeLogger()
        store = FakeStore(fail_on={"finish"})
        runner = self._runner(store, action, logger)
        self.assertFalse(runner.grab(WINDOW, make_candidate()))
        self.assertEqual(action.invokes, 1)
        self.assertIn("store_failed", [event for event, _ in logger.events])
        self.assertIn("grab_finished", [event for event, _ in logger.events])


class CloseFailureReportingTest(unittest.TestCase):
    def test_close_failure_still_reports_success_result(self) -> None:
        action = FakeAction()
        action.close = lambda window, popup, wait=True: False  # type: ignore[method-assign]
        logger = FakeLogger()
        store = FakeStore()
        config = Config(session=SessionConfig(window_title="测试群"))
        runner = GrabRunner(
            config, FakePerception(), action, store, logger
        )
        self.assertFalse(runner.grab(WINDOW, make_candidate()))

        events = [event for event, _ in logger.events]
        self.assertIn("grab_close_failed", events)
        self.assertIn("grab_finished", events)
        finished = next(
            fields for event, fields in logger.events if event == "grab_finished"
        )
        self.assertTrue(finished["close_failed"])
        self.assertEqual(finished["status"], GrabStatus.SUCCESS.value)
        self.assertFalse(finished["audit_failed"])
        self.assertEqual(store.finished[0][2]["error"], "close_failed")


class LoggerFailureTest(unittest.TestCase):
    def test_write_failure_sets_flag_without_raising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stamp = datetime.now().strftime("%Y%m%d")
            (Path(tmp) / f"events-{stamp}.jsonl").mkdir()
            logger = JsonlLogger(Path(tmp), "run", "session")
            logger.log("probe", value=1)
            self.assertTrue(logger.failed)

    def test_normal_write_keeps_flag_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logger = JsonlLogger(Path(tmp), "run", "session")
            logger.log("probe", value=1)
            self.assertFalse(logger.failed)
            self.assertTrue(logger.path.exists())


class FakeRunPerception:
    def find_target(self) -> WindowInfo:
        return WINDOW

    def health_check(self, window: WindowInfo) -> HealthReport:
        return HealthReport(ok=True, reason=None, rows=1, visible_rows=1)


class StaleElementToleranceTest(unittest.TestCase):
    def test_rows_skip_child_with_stale_property(self) -> None:
        from qqred.adapters.uia_perception import UiaPerception

        class StaleChild:
            @property
            def ClassName(self) -> str:
                raise RuntimeError("stale element")

        class RowChild:
            ClassName = "ml-item"

        class FakeMessageList:
            def GetChildren(self):
                return [StaleChild(), RowChild()]

        perception = UiaPerception(
            Config(session=SessionConfig(window_title="测试群"))
        )
        rows = perception._rows(FakeMessageList())
        self.assertEqual(len(rows), 1)
        self.assertIsInstance(rows[0], RowChild)


class QQStatusMonitorTest(unittest.TestCase):
    def _runner(self, logger: FakeLogger):
        from qqred.app.coordinator import ObserveRunner

        config = Config(session=SessionConfig(window_title="测试群"))
        return ObserveRunner(
            config, FakePerception(), logger, "run"
        )

    def test_missing_then_restarted(self) -> None:
        logger = FakeLogger()
        runner = self._runner(logger)
        with mock.patch(
            "qqred.app.coordinator.qq_processes", return_value=[]
        ), mock.patch(
            "qqred.app.coordinator.has_accessibility_flag", return_value=False
        ):
            runner._last_qq_check = 0
            reason = runner._check_qq_status()
        self.assertEqual(reason, "qq_missing")
        self.assertFalse(runner._qq_online)
        self.assertIn("qq_missing", [event for event, _ in logger.events])

        with mock.patch(
            "qqred.app.coordinator.qq_processes",
            return_value=[SimpleNamespace(pid=123)],
        ), mock.patch(
            "qqred.app.coordinator.has_accessibility_flag", return_value=True
        ):
            runner._last_qq_check = 0
            runner._check_qq_status()
        self.assertTrue(runner._qq_online)
        self.assertIn("qq_restarted", [event for event, _ in logger.events])

    def test_accessibility_lost_pauses(self) -> None:
        logger = FakeLogger()
        runner = self._runner(logger)
        with mock.patch(
            "qqred.app.coordinator.qq_processes",
            return_value=[SimpleNamespace(pid=123)],
        ), mock.patch(
            "qqred.app.coordinator.has_accessibility_flag", return_value=False
        ):
            runner._last_qq_check = 0
            reason = runner._check_qq_status()
        self.assertEqual(reason, "qq_accessibility_lost")
        self.assertFalse(runner._qq_online)
        self.assertIn(
            "qq_accessibility_lost", [event for event, _ in logger.events]
        )


class AutomaticAuditGateTest(unittest.TestCase):
    def test_automatic_pauses_when_log_unwritable(self) -> None:
        from qqred.app.coordinator import ObserveRunner

        config = Config(session=SessionConfig(window_title="测试群"))
        config.app.mode = "automatic"
        config.policy.allow_automatic = True
        logger = FakeLogger()
        logger.failed = True
        runner = ObserveRunner(
            config,
            FakeRunPerception(),
            logger,
            "run",
            grab_runner=None,
        )
        self.assertEqual(runner.run(duration_seconds=1), 1)


if __name__ == "__main__":
    unittest.main()
