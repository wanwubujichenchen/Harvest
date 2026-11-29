"""性能相关单元测试：元素缓存、窗口判定缓存与前台归还节奏。"""

from __future__ import annotations

import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from qqred.adapters.uia_cache import UiaElementCache
from qqred.adapters.window import WindowInfo
from qqred.config import Config, SessionConfig
from qqred.domain.models import Candidate, CardState, CardType

WINDOW = WindowInfo(
    pid=1,
    hwnd=0x2,
    title="测试群",
    class_name="Chrome_WidgetWin_1",
    rect=(0, 0, 100, 100),
    control=None,
)


class _FakeNode:
    def __init__(self, class_name: str, rect, children=()) -> None:
        self.ClassName = class_name
        self._rect = rect
        self._children = list(children)
        self.child_reads = 0

    @property
    def BoundingRectangle(self):
        if self._rect is None:
            raise RuntimeError("stale element")
        return SimpleNamespace(
            left=self._rect[0],
            top=self._rect[1],
            right=self._rect[2],
            bottom=self._rect[3],
        )

    def GetChildren(self):
        self.child_reads += 1
        return list(self._children)


class ElementCacheTest(unittest.TestCase):
    def test_retain_drops_rows_outside_current_view(self) -> None:
        cache = UiaElementCache()
        cache.remember_row(1, "a", object())
        cache.remember_row(1, "b", object())
        cache.remember_card(1, "a", object())
        cache.remember_card(1, "b", None)
        cache.retain_rows(1, {"b"})
        self.assertIsNone(cache.row(1, "a"))
        self.assertIsNotNone(cache.row(1, "b"))
        self.assertFalse(cache.card_known(1, "a"))
        self.assertTrue(cache.card_known(1, "b"))

    def test_invalidate_only_clears_target_window(self) -> None:
        cache = UiaElementCache()
        cache.remember_containers(1, "area1", "list1")
        cache.remember_containers(2, "area2", "list2")
        cache.remember_scrollbar(1, "track", "thumb")
        cache.invalidate(1)
        self.assertIsNone(cache.containers(1))
        self.assertIsNone(cache.scrollbar(1))
        self.assertEqual(cache.containers(2), ("area2", "list2"))

    def test_overlay_resolution_is_distinguishable(self) -> None:
        cache = UiaElementCache()
        self.assertFalse(cache.overlay_resolved(1))
        cache.remember_overlay(1, None)
        self.assertTrue(cache.overlay_resolved(1))
        self.assertIsNone(cache.overlay(1))


class GroupWindowClassifyTest(unittest.TestCase):
    def test_main_window_rejected_without_tree_walk(self) -> None:
        from qqred.adapters.uia_windows import GroupWindowDetector

        class ExplodingControl:
            def __getattr__(self, name: str):
                raise AssertionError(f"不应读取主窗口子树: {name}")

        window = WindowInfo(
            pid=1,
            hwnd=0x3,
            title="QQ",
            class_name="Chrome_WidgetWin_1",
            rect=(0, 0, 1, 1),
            control=ExplodingControl(),
        )
        detector = GroupWindowDetector("QQ.exe", "Chrome_WidgetWin_1")
        self.assertIsNone(detector._classify(window))
        self.assertIn(0x3, detector._main_hwnds)


class PerceptionCacheTest(unittest.TestCase):
    def _perception(self):
        from qqred.adapters.uia_perception import UiaPerception

        return UiaPerception(Config(session=SessionConfig(window_title="测试群")))

    def test_is_at_bottom_uses_cached_scrollbar(self) -> None:
        thumb = _FakeNode("v-scrollbar-thumb", (0, 50, 10, 100))
        track = _FakeNode("v-scrollbar-track", (0, 0, 10, 100), [thumb])
        area = _FakeNode("ml-area chat-msg-area__vlist", (0, 0, 100, 100), [track])
        perception = self._perception()

        self.assertTrue(perception._is_at_bottom(area, 0x2))
        reads = area.child_reads
        self.assertTrue(perception._is_at_bottom(area, 0x2))
        self.assertEqual(area.child_reads, reads, "第二次应直接复用滚动条元素")

    def test_scrollbar_cache_rebuilt_when_stale(self) -> None:
        thumb = _FakeNode("v-scrollbar-thumb", (0, 50, 10, 100))
        track = _FakeNode("v-scrollbar-track", (0, 0, 10, 100), [thumb])
        area = _FakeNode("ml-area chat-msg-area__vlist", (0, 0, 100, 100), [track])
        perception = self._perception()
        perception._is_at_bottom(area, 0x2)

        thumb._rect = None  # 旧滑块被虚拟列表回收
        new_thumb = _FakeNode("v-scrollbar-thumb", (0, 60, 10, 100))
        new_track = _FakeNode("v-scrollbar-track", (0, 0, 10, 100), [new_thumb])
        area._children = [new_track]

        self.assertTrue(perception._is_at_bottom(area, 0x2))
        cached = perception.cache.scrollbar(0x2)
        self.assertIsNotNone(cached)
        self.assertIs(cached[0], new_track)

    def test_card_absence_is_cached_per_row(self) -> None:
        row = _FakeNode("ml-item", (0, 0, 100, 20), [])
        perception = self._perception()

        self.assertEqual(perception._card_for_row(0x2, row, "row-1"), (None, None))
        # 越过负缓存有效期，模拟该行已稳定没有卡片
        perception.cache._card_checked[(0x2, "row-1")] -= 5.0
        reads = row.child_reads
        self.assertEqual(perception._card_for_row(0x2, row, "row-1"), (None, None))
        self.assertEqual(row.child_reads, reads, "无卡片的旧行不应重复遍历")

    def test_young_row_is_rechecked_for_late_card(self) -> None:
        row = _FakeNode("ml-item", (0, 0, 100, 20), [])
        perception = self._perception()

        self.assertEqual(perception._card_for_row(0x2, row, "row-1"), (None, None))
        reads = row.child_reads
        self.assertEqual(perception._card_for_row(0x2, row, "row-1"), (None, None))
        self.assertGreater(row.child_reads, reads, "新行需要重新确认卡片是否已渲染")

    def test_card_presence_is_cached_per_row(self) -> None:
        card = _FakeNode("lucky-money__bg", (10, 2, 90, 18))
        row = _FakeNode("ml-item", (0, 0, 100, 20), [card])
        perception = self._perception()

        found, rect = perception._card_for_row(0x2, row, "row-1")
        self.assertIs(found, card)
        self.assertEqual(rect, (10, 2, 90, 18))
        reads = row.child_reads
        found, _ = perception._card_for_row(0x2, row, "row-1")
        self.assertIs(found, card)
        self.assertEqual(row.child_reads, reads, "有卡片的行应复用缓存元素")

    def test_stale_cached_card_is_relocated(self) -> None:
        card = _FakeNode("lucky-money__bg", (10, 2, 90, 18))
        row = _FakeNode("ml-item", (0, 0, 100, 20), [card])
        perception = self._perception()
        perception._card_for_row(0x2, row, "row-1")

        card._rect = None  # 元素被虚拟列表回收
        found, rect = perception._card_for_row(0x2, row, "row-1")
        self.assertIs(found, card)
        self.assertIsNone(rect, "失效元素重新定位后仍取不到矩形，交由上层跳过")


class ActionCacheTest(unittest.TestCase):
    def _candidate(self, row_id: str) -> Candidate:
        now = datetime.now()
        return Candidate(
            session_id="test-group",
            account_scope="primary",
            message_key="key",
            message_row_id=row_id,
            row_index=0,
            row_count=1,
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

    def test_find_row_reuses_scanned_element(self) -> None:
        from qqred.adapters.uia_action import UiaAction

        class ExplodingControl:
            def __getattr__(self, name: str):
                raise AssertionError(f"不应重新遍历窗口: {name}")

        row = _FakeNode("ml-item", (0, 0, 10, 10))
        row.AutomationId = "row-1"
        cache = UiaElementCache()
        cache.remember_row(WINDOW.hwnd, "row-1", row)

        action = UiaAction(Config(session=SessionConfig(window_title="测试群")), cache)
        window = WindowInfo(
            pid=1,
            hwnd=WINDOW.hwnd,
            title="测试群",
            class_name="Chrome_WidgetWin_1",
            rect=(0, 0, 100, 100),
            control=ExplodingControl(),
        )
        self.assertIs(action._find_row(window, self._candidate("row-1")), row)


class ForegroundPolicyTest(unittest.TestCase):
    def _runner(self, window_mode: str = "independent_windows"):
        from qqred.app.coordinator import ObserveRunner

        config = Config(
            session=SessionConfig(
                window_mode=window_mode,
                window_title="测试群",
                target_chat="测试群" if window_mode == "main" else None,
            )
        )
        config.action.restore_foreground = True
        logger = mock.Mock()
        logger.failed = False
        runner = ObserveRunner(config, mock.Mock(), logger, "run")
        runner.window = WINDOW
        return runner

    def test_independent_mode_never_captures_foreground(self) -> None:
        runner = self._runner()
        with mock.patch("qqred.app.coordinator.is_foreground") as is_foreground:
            runner._capture_foreground(WINDOW)
            is_foreground.assert_not_called()
        self.assertIsNone(runner._restore_hwnd)

    def test_restore_waits_for_delay_unless_forced(self) -> None:
        runner = self._runner(window_mode="main")
        runner._restore_hwnd = 0xDEAD
        runner._restore_not_before = time.monotonic() + 60
        with mock.patch(
            "qqred.app.coordinator.set_foreground", return_value=True
        ) as set_foreground, mock.patch(
            "qqred.app.coordinator.foreground_hwnd", return_value=WINDOW.hwnd
        ), mock.patch(
            "qqred.app.coordinator.last_input_age_ms", return_value=99999
        ):
            runner._restore_foreground(require_user_active=False)
            set_foreground.assert_not_called()
            runner._restore_foreground(require_user_active=False, force=True)
            set_foreground.assert_called_once()
        self.assertIsNone(runner._restore_hwnd)


class ConfigDefaultTest(unittest.TestCase):
    def test_faster_defaults(self) -> None:
        config = Config(session=SessionConfig(window_title="测试群"))
        self.assertEqual(config.perception.poll_interval_ms, 100)
        self.assertEqual(config.action.focus_hold_seconds, 1)
        self.assertFalse(config.action.restore_foreground)


if __name__ == "__main__":
    unittest.main()
