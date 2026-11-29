"""扫描与动作共享的 UIA 元素缓存。

只缓存“元素引用与结构事实”（容器、消息行、卡片是否存在、滚动条），
不缓存卡片文字或状态：名称每次重新读取，避免把已被领走的卡片当成未领取。
任何一次读取失败都视为缓存失效，由调用方回退到重新定位。
"""

from __future__ import annotations

import time
from typing import Any


class UiaElementCache:
    def __init__(self) -> None:
        # 窗口句柄 -> (消息区容器, 消息列表容器)
        self._containers: dict[int, tuple[Any, Any | None]] = {}
        # (窗口句柄, 行 AutomationId) -> 消息行元素
        self._rows: dict[tuple[int, str], Any] = {}
        # (窗口句柄, 行 AutomationId) -> 红包卡片元素；None 表示该行已确认没有卡片
        self._cards: dict[tuple[int, str], Any | None] = {}
        # 上一次确认“有没有卡片”的时刻；新行刚出现时卡片可能尚未渲染。
        self._card_checked: dict[tuple[int, str], float] = {}
        # 窗口句柄 -> (滚动条轨道, 滑块)
        self._scrollbars: dict[int, tuple[Any, Any]] = {}
        # 窗口句柄 -> 弹窗浮层宿主；None 表示已确认找不到
        self._overlay: dict[int, Any | None] = {}

    def invalidate(self, hwnd: int | None = None) -> None:
        if hwnd is None:
            self._containers.clear()
            self._rows.clear()
            self._cards.clear()
            self._scrollbars.clear()
            self._overlay.clear()
            return
        self._containers.pop(hwnd, None)
        self._scrollbars.pop(hwnd, None)
        self._overlay.pop(hwnd, None)
        for key in [key for key in self._rows if key[0] == hwnd]:
            self._rows.pop(key, None)
        for key in [key for key in self._cards if key[0] == hwnd]:
            self._cards.pop(key, None)
            self._card_checked.pop(key, None)

    # ---------- 容器 ----------
    def containers(self, hwnd: int) -> tuple[Any, Any | None] | None:
        return self._containers.get(hwnd)

    def remember_containers(
        self, hwnd: int, area: Any, message_list: Any | None
    ) -> None:
        self._containers[hwnd] = (area, message_list)

    # ---------- 消息行 ----------
    def row(self, hwnd: int, row_id: str) -> Any | None:
        return self._rows.get((hwnd, row_id))

    def remember_row(self, hwnd: int, row_id: str, row: Any) -> None:
        self._rows[(hwnd, row_id)] = row

    def forget_row(self, hwnd: int, row_id: str) -> None:
        self._rows.pop((hwnd, row_id), None)

    # ---------- 红包卡片 ----------
    def card_known(self, hwnd: int, row_id: str) -> bool:
        return (hwnd, row_id) in self._cards

    def card(self, hwnd: int, row_id: str) -> Any | None:
        return self._cards.get((hwnd, row_id))

    def remember_card(self, hwnd: int, row_id: str, card: Any | None) -> None:
        key = (hwnd, row_id)
        # 结论不变时不刷新时刻，否则“新行”会一直被当成未定状态重复查找。
        if key not in self._cards or self._cards[key] is not card:
            self._card_checked[key] = time.monotonic()
        self._cards[key] = card

    def card_checked_age(self, hwnd: int, row_id: str) -> float | None:
        checked = self._card_checked.get((hwnd, row_id))
        if checked is None:
            return None
        return time.monotonic() - checked

    def forget_card(self, hwnd: int, row_id: str) -> None:
        self._cards.pop((hwnd, row_id), None)
        self._card_checked.pop((hwnd, row_id), None)

    def retain_rows(self, hwnd: int, row_ids: set[str]) -> None:
        """丢弃本轮未出现的行与卡片，避免缓存随群消息无限增长。"""
        for key in [key for key in self._rows if key[0] == hwnd and key[1] not in row_ids]:
            self._rows.pop(key, None)
        for key in [key for key in self._cards if key[0] == hwnd and key[1] not in row_ids]:
            self._cards.pop(key, None)
            self._card_checked.pop(key, None)

    # ---------- 滚动条 ----------
    def scrollbar(self, hwnd: int) -> tuple[Any, Any] | None:
        return self._scrollbars.get(hwnd)

    def remember_scrollbar(self, hwnd: int, track: Any, thumb: Any) -> None:
        self._scrollbars[hwnd] = (track, thumb)

    def forget_scrollbar(self, hwnd: int) -> None:
        self._scrollbars.pop(hwnd, None)

    # ---------- 弹窗浮层 ----------
    def overlay_resolved(self, hwnd: int) -> bool:
        return hwnd in self._overlay

    def overlay(self, hwnd: int) -> Any | None:
        return self._overlay.get(hwnd)

    def remember_overlay(self, hwnd: int, node: Any | None) -> None:
        self._overlay[hwnd] = node
