"""独立群窗口自动识别：只读枚举 QQ 顶层窗口，不产生输入。

用户把目标群拖出为独立聊天窗口后，QQ 会创建标题为群名的
``Chrome_WidgetWin_1`` 顶层窗口。这里按“聊天头部 + 群标记 + 消息列表，
且不含主窗口会话列表”识别这些窗口；主窗口、资料卡、搜索窗口和隐藏辅助
窗口都会被排除。
"""

from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any

from qqred.adapters.window import (
    WindowInfo,
    find_descendant,
    find_top_windows,
    is_minimized,
    is_window_visible,
)

HEADER_CLASS = "chat-header__contact-name"
SESSION_LIST_CLASS = "recent-contact-list"
MESSAGE_AREA_CLASS = "chat-msg-area__vlist"
GROUP_MARKERS = (
    "group-chat",
    "group-box",
    "group-member-list",
    "group_application",
    "group-notice",
)
# 资料卡/搜索等弹窗即使有聊天头部也不是群聊窗口。
EXCLUDED_TITLES = ("资料卡", "综合搜索")
_MAIN_TITLES = {"qq", "qqnt"}
_UNREAD_SUFFIX = re.compile(r"[\(（]\s*\d+\s*[\)）]\s*$")
# 判为非群窗口的句柄在此时长内不再重复分类；窗口标题或句柄变化会立即重试。
REJECT_TTL_SECONDS = 3.0


@dataclass(frozen=True)
class GroupWindow(WindowInfo):
    """一个已识别的独立群聊天窗口。"""

    group_name: str = ""
    group_key: str = ""
    display_name: str = ""
    minimized: bool = False


def title_matches_header(title: str, header: str) -> bool:
    """独立窗口标题通常是群名（过长会截断）；主窗口标题是 QQ。"""
    cleaned = _UNREAD_SUFFIX.sub("", (title or "").strip())
    cleaned = cleaned.rstrip("…. ").strip()
    name = (header or "").strip()
    if not cleaned or not name:
        return False
    return name == cleaned or name.startswith(cleaned) or cleaned.startswith(name)


def _has_class(control: Any, needles: tuple[str, ...], max_depth: int) -> bool:
    found = find_descendant(
        control,
        lambda node: any(needle in (node.ClassName or "") for needle in needles),
        max_depth=max_depth,
    )
    return found is not None


def _header_name(window: WindowInfo) -> str | None:
    header = find_descendant(
        window.control,
        lambda node: HEADER_CLASS in (node.ClassName or ""),
        max_depth=25,
    )
    if header is None:
        return None
    return (header.Name or "").strip() or None


class GroupWindowDetector:
    """带缓存的群窗口检测器。

    已确认的窗口只需用 Win32 信息刷新标题/最小化状态；只有新窗口或标题
    变化时才重新遍历 UIA 树，避免每轮扫描都做多次深度搜索。
    """

    def __init__(self, process_name: str, window_class: str) -> None:
        self.process_name = process_name
        self.window_class = window_class
        self._known: dict[int, GroupWindow] = {}
        self._main_hwnds: set[int] = set()
        # 句柄 -> (标题, 判定时刻)；避免每轮都重新遍历非群窗口的整棵子树。
        self._rejected: dict[int, tuple[str, float]] = {}

    def detect(self) -> list[GroupWindow]:
        now = time.monotonic()
        windows = find_top_windows(self.process_name, self.window_class)
        by_hwnd = {window.hwnd: window for window in windows}
        for hwnd in list(self._known):
            if hwnd not in by_hwnd:
                self._known.pop(hwnd, None)
        for hwnd in list(self._rejected):
            if hwnd not in by_hwnd:
                self._rejected.pop(hwnd, None)
        self._main_hwnds &= set(by_hwnd)

        groups: list[GroupWindow] = []
        for window in windows:
            if not is_window_visible(window.hwnd) or not window.title.strip():
                continue
            cached = self._known.get(window.hwnd)
            group: GroupWindow | None
            if cached is not None and cached.title == window.title:
                group = replace(
                    cached,
                    pid=window.pid,
                    control=window.control,
                    rect=window.rect,
                    minimized=is_minimized(window.hwnd),
                )
            else:
                rejected = self._rejected.get(window.hwnd)
                if (
                    rejected is not None
                    and rejected[0] == window.title
                    and now - rejected[1] < REJECT_TTL_SECONDS
                ):
                    continue
                group = self._classify(window)
                if group is None:
                    self._known.pop(window.hwnd, None)
                    self._rejected[window.hwnd] = (window.title, now)
                else:
                    self._known[window.hwnd] = group
                    self._rejected.pop(window.hwnd, None)
            if group is not None:
                groups.append(group)
        return _finalize(groups)

    def invalidate(self, hwnd: int | None = None) -> None:
        if hwnd is None:
            self._known.clear()
            self._main_hwnds.clear()
            self._rejected.clear()
        else:
            self._known.pop(hwnd, None)
            self._main_hwnds.discard(hwnd)
            self._rejected.pop(hwnd, None)

    def _classify(self, window: WindowInfo) -> GroupWindow | None:
        if window.hwnd in self._main_hwnds:
            return None
        if any(title in window.title for title in EXCLUDED_TITLES):
            return None

        # 主窗口标题固定为 QQ/QQNT；用标题直接排除，避免每次遍历整棵主窗口树。
        if window.title.strip().lower() in _MAIN_TITLES:
            self._main_hwnds.add(window.hwnd)
            return None

        header_name = _header_name(window)
        if header_name is None:
            return None

        # 主窗口也包含当前群聊的头部和消息列表，必须用会话列表排除。
        if (
            window.title.strip().lower() in _MAIN_TITLES
            or not title_matches_header(window.title, header_name)
        ):
            if _has_class(window.control, (SESSION_LIST_CLASS,), max_depth=25):
                self._main_hwnds.add(window.hwnd)
                return None

        if not _has_class(window.control, GROUP_MARKERS, max_depth=30):
            return None
        if not _has_class(window.control, (MESSAGE_AREA_CLASS,), max_depth=30):
            return None

        return GroupWindow(
            pid=window.pid,
            hwnd=window.hwnd,
            title=window.title,
            class_name=window.class_name,
            rect=window.rect,
            control=window.control,
            group_name=header_name,
            minimized=is_minimized(window.hwnd),
        )


def _finalize(groups: list[GroupWindow]) -> list[GroupWindow]:
    counts = Counter(group.group_name for group in groups)
    finalized: list[GroupWindow] = []
    for group in groups:
        duplicate = counts[group.group_name] > 1
        label = (
            f"{group.group_name} ({group.hwnd:#x})"
            if duplicate
            else group.group_name
        )
        key = (
            f"{group.group_name}#{group.hwnd:08x}"
            if duplicate
            else group.group_name
        )
        finalized.append(
            replace(group, group_key=key, display_name=label)
        )
    finalized.sort(key=lambda item: (item.group_name, item.hwnd))
    return finalized


def detect_group_windows(process_name: str, window_class: str) -> list[GroupWindow]:
    """完整检测一次；适合 UI 手动刷新或运行前预检。"""
    return GroupWindowDetector(process_name, window_class).detect()
