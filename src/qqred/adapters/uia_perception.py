"""UIA 感知适配器：只扫描 QQ 群窗口的可见红包卡片，不执行动作。"""

from __future__ import annotations

import importlib.metadata
import time
from datetime import datetime
from typing import Any

from qqred.adapters.uia_cache import UiaElementCache
from qqred.adapters.uia_nav import (
    SESSION_LIST_CLASS,
    chat_header,
)
from qqred.adapters.uia_windows import GroupWindow, detect_group_windows
from qqred.adapters.window import (
    WindowInfo,
    find_descendant,
    find_top_windows,
    find_windows,
    focus_window,
    get_children,
    is_foreground,
    last_input_age_ms,
    rect_of,
)
from qqred.config import Config
from qqred.domain.models import (
    Candidate,
    CardState,
    CardType,
    HealthReport,
    PerceptionError,
    ScanResult,
)
from qqred.domain.policy import (
    candidate_confidence,
    make_message_key,
    parse_card_name,
    rect_visible,
)

MESSAGE_AREA_CLASS = "chat-msg-area__vlist"
MESSAGE_LIST_CLASS = "ml-list"
MESSAGE_ITEM_CLASS = "ml-item"
CARD_CLASS = "lucky-money__bg"
SENDER_CLASS = "avatar-span"
# 新出现的消息行可能晚于卡片渲染；这段时间内“没有卡片”的结论不作数。
_CARD_NEGATIVE_TTL_S = 1.0


def _adapter_version() -> str:
    try:
        return importlib.metadata.version("uiautomation")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _is_card(node: Any) -> bool:
    return CARD_CLASS in (node.ClassName or "")


class UiaPerception:
    def __init__(
        self, config: Config, cache: UiaElementCache | None = None
    ) -> None:
        self.config = config
        self.adapter_name = "windows_uia"
        self.adapter_version = _adapter_version()
        # 每个窗口单独缓存容器与元素；多群窗口之间互不干扰。
        # 动作层可传入同一实例，复用扫描阶段已定位的元素。
        self.cache = cache if cache is not None else UiaElementCache()

    def invalidate(self, hwnd: int | None = None) -> None:
        self.cache.invalidate(hwnd)

    def detect_group_windows(self) -> list[GroupWindow]:
        """只读检测用户拖出的独立群窗口。"""
        return detect_group_windows(
            self.config.platform.process_name,
            self.config.platform.window_class,
        )

    def find_target(self) -> WindowInfo:
        if self.config.session.window_mode == "independent_windows":
            windows = self.detect_group_windows()
            if not windows:
                raise PerceptionError(
                    "group_window_not_found",
                    "未检测到独立群窗口，请先把目标群拖出为独立聊天窗口",
                )
            if len(windows) > 1:
                names = ", ".join(repr(window.group_name) for window in windows)
                raise PerceptionError("window_ambiguous", f"检测到多个群窗口: {names}")
            return windows[0]
        if self.config.session.window_mode == "main":
            windows = find_top_windows(
                process_name=self.config.platform.process_name,
                window_class=self.config.platform.window_class,
                title=self.config.session.window_title,
            )
            # 主窗口是唯一包含会话列表的窗口；隐藏或最小化时树仍可读。
            for window in windows:
                try:
                    session_list = find_descendant(
                        window.control,
                        lambda node: SESSION_LIST_CLASS in (node.ClassName or ""),
                        max_depth=25,
                    )
                except Exception:
                    session_list = None
                if session_list is not None:
                    return window
            if not windows:
                raise PerceptionError(
                    "window_not_found",
                    f"未找到标题为 {self.config.session.window_title!r} 的 QQ 主窗口",
                )
            return windows[0]

        windows = find_windows(
            process_name=self.config.platform.process_name,
            window_class=self.config.platform.window_class,
            title=self.config.session.window_title,
        )
        if not windows:
            raise PerceptionError(
                "window_not_found",
                f"未找到标题为 {self.config.session.window_title!r} 的 QQ 窗口",
            )
        if len(windows) > 1:
            titles = ", ".join(repr(window.title) for window in windows)
            raise PerceptionError("window_ambiguous", f"匹配到多个 QQ 窗口: {titles}")
        return windows[0]

    def ensure_focus(self, window: WindowInfo, force: bool = False) -> WindowInfo:
        if self.config.session.window_mode == "independent_windows":
            # 独立群窗口在失焦/最小化时仍可读、可 Invoke；扫描和领取都不抢前台。
            return window
        if (
            not force
            and self.config.session.window_mode == "main"
        ):
            # 主窗口的消息行在失焦时仍可读，扫描不抢前台。
            return window
        if not force and not self.config.perception.focus_before_scan:
            return window
        if is_foreground(window.hwnd):
            return window

        if not force and self.config.perception.pause_on_user_active:
            age = last_input_age_ms()
            if age < self.config.action.respect_user_input_ms:
                raise PerceptionError(
                    "user_active",
                    f"用户最近 {age}ms 内有键鼠输入，暂不抢焦点",
                )

        refreshed = focus_window(window, self.config.perception.focus_settle_ms)
        if refreshed is None or not is_foreground(window.hwnd):
            raise PerceptionError("focus_failed", "目标窗口聚焦失败")
        return refreshed

    def active_chat(self, window: WindowInfo) -> str | None:
        return chat_header(window.control)

    def _message_area(self, window: WindowInfo) -> Any:
        cached = self.cache.containers(window.hwnd)
        if cached is not None:
            return cached[0]
        area = find_descendant(
            window.control,
            lambda node: MESSAGE_AREA_CLASS in (node.ClassName or ""),
            max_depth=30,
        )
        if area is None:
            raise PerceptionError("message_list_missing", "未找到消息列表容器")
        self.cache.remember_containers(window.hwnd, area, None)
        return area

    def _message_list(self, window: WindowInfo, area: Any) -> Any:
        cached = self.cache.containers(window.hwnd)
        if cached is not None and cached[1] is not None:
            return cached[1]
        message_list = find_descendant(
            area,
            lambda node: MESSAGE_LIST_CLASS in (node.ClassName or ""),
            max_depth=3,
        )
        if message_list is None:
            raise PerceptionError("ml_list_missing", "未找到 ml-list")
        self.cache.remember_containers(window.hwnd, area, message_list)
        return message_list

    def _rows(self, message_list: Any) -> list[Any]:
        rows: list[Any] = []
        for child in get_children(message_list):
            try:
                if MESSAGE_ITEM_CLASS in (child.ClassName or ""):
                    rows.append(child)
            except Exception:
                # 虚拟列表刷新时子元素可能瞬间失效；跳过该行。
                continue
        return rows

    @staticmethod
    def _thumb_at_bottom(track: Any, thumb: Any, tolerance_px: int) -> bool | None:
        track_rect = rect_of(track)
        thumb_rect = rect_of(thumb)
        if track_rect is None or thumb_rect is None:
            return None
        return thumb_rect[3] >= track_rect[3] - tolerance_px

    def _is_at_bottom(self, area: Any, hwnd: int) -> bool | None:
        """判断列表是否在底部；滚动条元素按窗口缓存，失效后再全树重找。"""
        cached = self.cache.scrollbar(hwnd)
        if cached is not None:
            at_bottom = self._thumb_at_bottom(
                cached[0], cached[1], self.config.perception.bottom_tolerance_px
            )
            if at_bottom is not None:
                return at_bottom
            self.cache.forget_scrollbar(hwnd)
        track = find_descendant(
            area,
            lambda node: "v-scrollbar-track" in (node.ClassName or ""),
            max_depth=3,
        )
        if track is None:
            return None
        thumb = find_descendant(
            track,
            lambda node: "v-scrollbar-thumb" in (node.ClassName or ""),
            max_depth=2,
        )
        if thumb is None:
            return None
        self.cache.remember_scrollbar(hwnd, track, thumb)
        return self._thumb_at_bottom(
            track, thumb, self.config.perception.bottom_tolerance_px
        )

    def _card_for_row(
        self, hwnd: int, row: Any, row_id: str | None
    ) -> tuple[Any | None, Any | None]:
        """按行缓存“有没有卡片”这一结构事实；卡片名称仍每次实时读取。"""
        if row_id and self.cache.card_known(hwnd, row_id):
            card = self.cache.card(hwnd, row_id)
            if card is None:
                age = self.cache.card_checked_age(hwnd, row_id)
                if age is not None and age >= _CARD_NEGATIVE_TTL_S:
                    return None, None
                # 行刚出现，卡片可能还没渲染；继续向下重新查找。
            else:
                rect = rect_of(card)
                if rect is not None:
                    return card, rect
                # 缓存的元素已失效，下面重新定位并覆盖缓存。
        card = find_descendant(row, _is_card, max_depth=8)
        rect = rect_of(card) if card is not None else None
        if row_id:
            self.cache.remember_card(hwnd, row_id, card)
        return card, rect

    def health_check(self, window: WindowInfo) -> HealthReport:
        try:
            window = self.ensure_focus(window)
            area = self._message_area(window)
            message_list = self._message_list(window, area)
            viewport = rect_of(area)
            rows = self._rows(message_list)
            if not rows:
                self.invalidate(window.hwnd)
                area = self._message_area(window)
                message_list = self._message_list(window, area)
                viewport = rect_of(area)
                rows = self._rows(message_list)
            visible_rows = [
                row for row in rows if rect_visible(rect_of(row), viewport)
            ]
            if not visible_rows:
                return HealthReport(
                    ok=False,
                    reason="no_visible_rows",
                    rows=len(rows),
                    visible_rows=0,
                )
            return HealthReport(
                ok=True,
                reason=None,
                rows=len(rows),
                visible_rows=len(visible_rows),
            )
        except PerceptionError as exc:
            return HealthReport(
                ok=False,
                reason=exc.reason,
                rows=0,
                visible_rows=0,
            )

    def _find_sender(self, row: Any) -> str | None:
        node = find_descendant(
            row,
            lambda child: SENDER_CLASS in (child.ClassName or "")
            and bool((child.Name or "").strip()),
            max_depth=8,
        )
        if node is None:
            return None
        return (node.Name or "").strip() or None

    def scan(self, window: WindowInfo) -> ScanResult:
        try:
            return self._scan_once(window)
        except PerceptionError:
            raise
        except Exception:
            # 消息行可能在扫描中途被虚拟列表回收；失效缓存后重试一次。
            self.invalidate(window.hwnd)
            try:
                return self._scan_once(window)
            except PerceptionError:
                raise
            except Exception as exc:
                raise PerceptionError("scan_error", f"UIA 扫描异常: {exc}") from exc

    def _scan_once(self, window: WindowInfo) -> ScanResult:
        started = time.perf_counter()
        window = self.ensure_focus(window)
        area = self._message_area(window)
        message_list = self._message_list(window, area)
        viewport = rect_of(area)
        rows = self._rows(message_list)
        if not rows:
            # 缓存的元素可能已失效；重新解析一次再判定。
            self.invalidate(window.hwnd)
            area = self._message_area(window)
            message_list = self._message_list(window, area)
            viewport = rect_of(area)
            rows = self._rows(message_list)
        if not rows:
            raise PerceptionError("no_message_rows", "ml-list 没有 ml-item")

        candidates: list[Candidate] = []
        visible_rows = 0
        row_count = len(rows)
        touched_rows: set[str] = set()
        # automatic 只关心最后几行；减少后台窗口的 UIA 查询次数，降低卡顿。
        first_ordinal = 0
        if self.config.app.mode == "automatic":
            first_ordinal = max(
                0, row_count - self.config.perception.fresh_row_window - 1
            )
        for ordinal, row in enumerate(rows):
            row_rect = rect_of(row)
            if self.config.perception.visible_only and not rect_visible(
                row_rect, viewport
            ):
                continue
            visible_rows += 1
            if ordinal < first_ordinal:
                continue

            try:
                row_id = (row.AutomationId or "").strip() or None
            except Exception:
                # 消息行已失效；丢弃该观测，下一轮重新读取。
                continue
            if row_id:
                touched_rows.add(row_id)
                # 供动作层直接复用，省掉重扫全部消息行。
                self.cache.remember_row(window.hwnd, row_id, row)

            card, card_rect = self._card_for_row(window.hwnd, row, row_id)
            if card is None:
                continue
            if self.config.perception.visible_only and not rect_visible(
                card_rect, viewport
            ):
                continue

            try:
                card_text = card.Name or ""
            except Exception:
                # 卡片元素已失效；丢弃本轮缓存，下一轮重新定位。
                if row_id:
                    self.cache.forget_card(window.hwnd, row_id)
                continue
            info = parse_card_name(card_text)
            sender = self._find_sender(row)
            group_name = getattr(window, "group_name", None) or None
            # 群窗口用群名（重名时带窗口句柄）作为去重作用域，避免多个窗口
            # 的消息行 AutomationId 相同而互相覆盖。
            scope_id = getattr(window, "group_key", None) or self.config.session.id
            message_key = make_message_key(
                account_scope=self.config.session.account_scope,
                session_id=scope_id,
                row_id=row_id,
                sender=sender,
                card_text=card_text,
                ordinal=ordinal,
            )
            confidence = candidate_confidence(
                row_id=row_id,
                type_known=info.card_type != CardType.UNKNOWN,
                state_known=info.state != CardState.UNKNOWN,
            )
            now = datetime.now()
            candidates.append(
                Candidate(
                    session_id=self.config.session.id,
                    account_scope=self.config.session.account_scope,
                    group_name=group_name,
                    message_key=message_key,
                    message_row_id=row_id,
                    row_index=ordinal,
                    row_count=row_count,
                    sender=sender,
                    time_text=None,
                    card_text=card_text,
                    title=info.title,
                    state=info.state,
                    card_type=info.card_type,
                    confidence=confidence,
                    identity_stable=row_id is not None,
                    bbox=card_rect,
                    first_seen=now,
                    last_seen=now,
                    adapter=self.adapter_name,
                    adapter_version=self.adapter_version,
                )
            )

        if visible_rows == 0:
            raise PerceptionError("no_visible_rows", "消息列表没有可见行")

        # 只保留本轮仍然存在的行，缓存不随群消息增长。
        self.cache.retain_rows(window.hwnd, touched_rows)

        elapsed_ms = (time.perf_counter() - started) * 1000
        return ScanResult(
            candidates=candidates,
            rows=len(rows),
            visible_rows=visible_rows,
            viewport=viewport,
            at_bottom=self._is_at_bottom(area, window.hwnd),
            elapsed_ms=elapsed_ms,
        )
