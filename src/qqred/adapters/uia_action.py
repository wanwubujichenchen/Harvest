"""UIA 动作适配器：Invoke 卡片、读取结果、关闭结果弹窗、向下回到底部。"""

from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes
from decimal import Decimal, InvalidOperation
from typing import Any

# pyrefly: ignore[missing-import]
import uiautomation as auto

from qqred.adapters.uia_cache import UiaElementCache
from qqred.adapters.uia_nav import chat_header, session_items, session_name
from qqred.adapters.window import (
    WindowInfo,
    find_descendant,
    get_children,
    is_minimized,
    minimize_window,
    rect_of,
    show_window,
)
from qqred.config import Config
from qqred.domain.models import (
    ActionError,
    Candidate,
    CardState,
    GrabResult,
    GrabStatus,
)
from qqred.domain.policy import parse_card_name, rect_visible

MESSAGE_AREA_CLASS = "chat-msg-area__vlist"
MESSAGE_LIST_CLASS = "ml-list"
MESSAGE_ITEM_CLASS = "ml-item"
CARD_CLASS = "lucky-money__bg"
# 弹窗宿主：结果弹窗挂在应用主题根下（主题根 > 匿名容器 > q-popup > 弹窗），
# 不在聊天容器内部，因此必须从主题根开始搜索。
POPUP_HOST_CLASS = "q-theme-tokens-dark"
POPUP_HOST_DEPTH = 6
# 弹窗轮询：常规轮次只查宿主（约 10ms）；全窗搜索每 0.5 秒兜底一次。
POPUP_POLL_INTERVAL_S = 0.05
POPUP_FULL_SEARCH_INTERVAL_S = 0.5
# 弹窗元素先出现、内部容器后渲染（入场动画期间类名带 enter-from），
# 读取结果前先等就绪，避免把动画中的空弹窗当成“无法归类”。
POPUP_READY_POLL_INTERVAL_S = 0.05
# 自己发送的红包点开后是领取详情页，内部容器与领取结果弹窗不同。
DETAIL_CONTAINER_CLASS = "detail-container"
DETAIL_TITLE_TEXT = "领取详情"
POPUP_CLASSES = ("send-lucky-money-dialog", "q-popup__main")
CLOSE_ICON_CLASS = "lucky-money-close-icon"
PRICE_CLASS = "price"
STATUS_CLASS = "save-word"

# 红包“已被抢光/派完”这一类文案。2026-11-30 实测拼手气红包的真实措辞是
# “来晚一步，领完啦”（尾字是“啦”不是“了”），所以用“领完”做词根，
# 避免再按整句穷举。
EXHAUSTED_MARKERS = (
    "手慢了",
    "来晚一步",
    "领完",
    "抢光",
    "抢完",
    "派完",
)
TAKEN_MARKERS = ("已被领取", "已领取")

_AMOUNT = re.compile(r"(\d+(?:\.\d{1,2})?)")

INPUT_MOUSE = 0
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", wintypes.WPARAM),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", wintypes.WPARAM),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


def parse_amount(text: str | None) -> Decimal | None:
    match = _AMOUNT.search(text or "")
    if not match:
        return None
    try:
        return Decimal(match.group(1))
    except InvalidOperation:
        return None


def classify_result(text: str | None) -> GrabStatus:
    value = text or ""
    if any(marker in value for marker in ("已存入", "余额", "领取成功")):
        return GrabStatus.SUCCESS
    if any(marker in value for marker in EXHAUSTED_MARKERS):
        return GrabStatus.FINISHED
    if any(marker in value for marker in TAKEN_MARKERS):
        return GrabStatus.ALREADY_TAKEN
    if "已过期" in value:
        return GrabStatus.EXPIRED
    if any(marker in value for marker in ("专属", "口令", "语音")):
        return GrabStatus.SKIPPED
    if "网络" in value:
        return GrabStatus.NETWORK_ERROR
    return GrabStatus.UNKNOWN


def _first_text(control: Any | None) -> str | None:
    if control is None:
        return None
    name = (control.Name or "").strip()
    if name:
        return name
    child = find_descendant(
        control,
        lambda node: node.ControlTypeName == "TextControl"
        and bool((node.Name or "").strip()),
        max_depth=4,
    )
    return (child.Name or "").strip() if child is not None else None


def _collect_texts(control: Any, max_nodes: int = 200) -> list[str]:
    texts: list[str] = []

    def walk(node: Any, depth: int) -> None:
        if len(texts) >= max_nodes or depth > 12:
            return
        try:
            name = (node.Name or "").strip()
            if name and node.ControlTypeName in (
                "TextControl",
                "ButtonControl",
                "HyperlinkControl",
            ):
                if name not in texts:
                    texts.append(name)
        except Exception:
            pass
        for child in get_children(node):
            walk(child, depth + 1)

    walk(control, 0)
    return texts


class UiaAction:
    def __init__(
        self, config: Config, cache: UiaElementCache | None = None
    ) -> None:
        self.config = config
        # 与扫描层共享同一份元素缓存时，可直接复用已定位的容器、行与卡片。
        self.cache = cache if cache is not None else UiaElementCache()

    def _message_list(self, window: WindowInfo) -> Any:
        cached = self.cache.containers(window.hwnd)
        if cached is not None and cached[1] is not None:
            return cached[0], cached[1]
        area = find_descendant(
            window.control,
            lambda node: MESSAGE_AREA_CLASS in (node.ClassName or ""),
            max_depth=30,
        )
        if area is None:
            raise ActionError("message_list_missing", "未找到消息列表容器")
        message_list = find_descendant(
            area,
            lambda node: MESSAGE_LIST_CLASS in (node.ClassName or ""),
            max_depth=3,
        )
        if message_list is None:
            raise ActionError("ml_list_missing", "未找到 ml-list")
        self.cache.remember_containers(window.hwnd, area, message_list)
        return area, message_list

    @staticmethod
    def _row_id(row: Any) -> str | None:
        try:
            return (row.AutomationId or "").strip() or None
        except Exception:
            return None

    def _find_row(self, window: WindowInfo, candidate: Candidate) -> Any:
        if not candidate.message_row_id:
            raise ActionError("row_id_missing", "候选没有稳定的 AutomationId")
        row_id = candidate.message_row_id
        cached = self.cache.row(window.hwnd, row_id)
        if cached is not None:
            if self._row_id(cached) == row_id:
                return cached
            # 行元素被虚拟列表回收后可能复用给其他消息，键一致才可信。
            self.cache.forget_row(window.hwnd, row_id)
        # 缓存未命中或已失效：遍历一次；失败时失效容器缓存再重试。
        for attempt in range(2):
            _, message_list = self._message_list(window)
            for row in get_children(message_list):
                try:
                    if MESSAGE_ITEM_CLASS not in (row.ClassName or ""):
                        continue
                except Exception:
                    continue
                if self._row_id(row) == row_id:
                    self.cache.remember_row(window.hwnd, row_id, row)
                    return row
            if attempt == 0:
                self.cache.invalidate(window.hwnd)
        raise ActionError("row_missing", "未找到候选所在的消息行")

    def _cached_card(self, window: WindowInfo, row_id: str | None) -> Any | None:
        if not row_id:
            return None
        card = self.cache.card(window.hwnd, row_id)
        if card is None:
            return None
        # BoundingRectangle 是实时读取；取不到说明元素已被回收。
        if rect_of(card) is None:
            self.cache.forget_card(window.hwnd, row_id)
            return None
        return card

    def find_card(self, window: WindowInfo, candidate: Candidate) -> Any:
        row = self._find_row(window, candidate)
        card = self._cached_card(window, candidate.message_row_id)
        if card is None:
            card = find_descendant(
                row,
                lambda node: CARD_CLASS in (node.ClassName or ""),
                max_depth=8,
            )
        if card is None:
            raise ActionError("card_missing", "消息行中没有红包卡片")
        try:
            card_name = card.Name or ""
        except Exception as exc:
            raise ActionError("card_stale", f"卡片元素已失效: {exc}") from exc
        info = parse_card_name(card_name)
        if info.card_type != candidate.card_type:
            raise ActionError(
                "candidate_type_changed",
                f"卡片类型变为 {info.card_type.value}，期望 {candidate.card_type.value}",
            )
        if info.state != CardState.UNOPENED:
            raise ActionError("candidate_stale", f"卡片状态变为 {info.state.value}")
        area, _ = self._message_list(window)
        if not rect_visible(rect_of(card), rect_of(area)):
            raise ActionError("candidate_not_visible", "卡片不在可视区域")
        return card

    def invoke(self, window: WindowInfo, candidate: Candidate) -> None:
        card = self.find_card(window, candidate)
        pattern = card.GetPattern(auto.PatternId.InvokePattern)
        if pattern is None:
            raise ActionError("invoke_unavailable", "卡片不支持 Invoke")
        try:
            pattern.Invoke()
        except Exception as exc:
            raise ActionError("invoke_failed", f"Invoke 失败: {exc}") from exc

    def _invoke(self, control: Any) -> bool:
        pattern = control.GetPattern(auto.PatternId.InvokePattern)
        if pattern is None:
            return False
        try:
            pattern.Invoke()
            return True
        except Exception:
            return False

    def ensure_chat(self, window: WindowInfo, chat_name: str) -> bool:
        """确保主窗口当前显示目标群；必要时先返回再 Invoke 会话项。"""
        if chat_header(window.control) == chat_name:
            return True
        back = find_descendant(
            window.control,
            lambda child: "list-back" in (child.ClassName or ""),
            max_depth=25,
        )
        if back is not None:
            self._invoke(back)
            time.sleep(0.8)
        for item in session_items(window.control):
            if session_name(item) == chat_name:
                if not self._invoke(item):
                    return False
                time.sleep(1.0)
                return chat_header(window.control) == chat_name
        return False

    @staticmethod
    def _is_popup(node: Any) -> bool:
        return any(class_name in (node.ClassName or "") for class_name in POPUP_CLASSES)

    @staticmethod
    def _alive(control: Any) -> bool:
        """元素是否仍在界面上；BoundingRectangle 与 IsOffscreen 都是实时读取。"""
        try:
            if rect_of(control) is None:
                return False
            return not control.IsOffscreen
        except Exception:
            return False

    def _overlay_scope(self, window: WindowInfo) -> Any | None:
        """弹窗宿主（应用主题根）；找不到时返回 None，调用方退回全窗搜索。"""
        if self.cache.overlay_resolved(window.hwnd):
            return self.cache.overlay(window.hwnd)
        scope = None
        try:
            cached = self.cache.containers(window.hwnd)
            area = cached[0] if cached is not None else None
            if area is None:
                area = find_descendant(
                    window.control,
                    lambda node: MESSAGE_AREA_CLASS in (node.ClassName or ""),
                    max_depth=30,
                )
            node = area
            for _ in range(12):
                if node is None:
                    break
                node = node.GetParentControl()
                if node is None:
                    break
                if POPUP_HOST_CLASS in (node.ClassName or ""):
                    scope = node
                    break
        except Exception:
            scope = None
        self.cache.remember_overlay(window.hwnd, scope)
        return scope

    def find_popup(
        self, window: WindowInfo, *, allow_full: bool = True
    ) -> Any | None:
        """先查弹窗宿主，未命中时按需退回全窗搜索。"""
        scope = self._overlay_scope(window)
        if scope is not None:
            found = find_descendant(scope, self._is_popup, max_depth=POPUP_HOST_DEPTH)
            if found is not None:
                return found
        if not allow_full:
            return None
        return find_descendant(window.control, self._is_popup, max_depth=30)

    def wait_result(self, window: WindowInfo, timeout_ms: int) -> Any | None:
        """等待结果弹窗。

        弹窗出现前每次轮询只查宿主（约 10ms），全窗搜索降级为每 0.5 秒兜底一次，
        避免空窗期每次轮询都付一次整棵树遍历。
        """
        deadline = time.monotonic() + max(0, timeout_ms) / 1000
        next_full = (
            time.monotonic()
            if self._overlay_scope(window) is None
            else time.monotonic() + POPUP_FULL_SEARCH_INTERVAL_S
        )
        while time.monotonic() < deadline:
            popup = self.find_popup(window, allow_full=False)
            if popup is not None:
                return popup
            if time.monotonic() >= next_full:
                popup = self.find_popup(window)
                if popup is not None:
                    return popup
                next_full = time.monotonic() + POPUP_FULL_SEARCH_INTERVAL_S
            time.sleep(POPUP_POLL_INTERVAL_S)
        return None

    @staticmethod
    def _class_of(control: Any) -> str | None:
        try:
            return control.ClassName or ""
        except Exception:
            return None

    def _is_detail_view(self, popup: Any) -> bool:
        """领取详情页（自己发送的红包）与领取结果弹窗顶层类名相同，靠内部结构区分。

        正常结果弹窗是 ``container > info-container``，详情页是
        ``container > detail-container``，标题文本为“领取详情”。动画期间容器可能
        尚未出现，所以同时用标题文本兜底。
        """
        found = find_descendant(
            popup,
            lambda node: DETAIL_CONTAINER_CLASS in (node.ClassName or "")
            or (
                node.ControlTypeName == "TextControl"
                and (node.Name or "").strip() == DETAIL_TITLE_TEXT
            ),
            max_depth=4,
        )
        return found is not None

    def read_result(self, popup: Any, timeout_ms: int = 600) -> GrabResult:
        """读取结果弹窗。

        弹窗元素先于内部容器出现（入场动画期间类名带 ``enter-from``），因此先等
        “就绪”——详情页容器、金额或状态文本任一出现——再一次性分类。失败弹窗本来
        就没有 ``price``/``save-word``，等待上限由 ``result_ready_timeout_ms``
        决定，不再固定空转 2 秒。
        """
        popup_class = self._class_of(popup)
        deadline = time.monotonic() + max(0, timeout_ms) / 1000
        amount: Decimal | None = None
        status_text: str | None = None
        price_node: Any | None = None
        status_node: Any | None = None
        texts: list[str] = []
        attempt = 0
        while True:
            # 详情页判定要遍历子树，成本高于字段读取；首轮必查（多数详情页立即
            # 渲染），之后每 4 轮（约 200ms）复查一次，兼顾动画期间晚渲染。
            if attempt % 4 == 0 and self._is_detail_view(popup):
                # 自己发送的红包无法领取；立即返回，由调用方关闭并继续。
                return GrabResult(
                    status=GrabStatus.SELF_PACKET,
                    amount=None,
                    raw_text=None,
                    latency_ms=0,
                    popup_class=popup_class,
                    detail_view=True,
                )
            price_node = find_descendant(
                popup,
                lambda node: PRICE_CLASS in (node.ClassName or ""),
                max_depth=6,
            )
            amount_text = _first_text(price_node)
            amount = parse_amount(amount_text)

            status_node = find_descendant(
                popup,
                lambda node: STATUS_CLASS in (node.ClassName or ""),
                max_depth=6,
            )
            status_text = _first_text(status_node)
            if status_text or amount is not None:
                break
            # 失败弹窗没有 price/save-word，读全文即可定性。每 4 轮读一次全文，
            # 一旦命中已知文案就立刻返回，不再等满 result_ready_timeout_ms。
            if attempt % 4 == 0:
                texts = _collect_texts(popup)
                joined = " | ".join(texts)
                if texts and classify_result(joined) != GrabStatus.UNKNOWN:
                    status_text = joined
                    break
            if time.monotonic() >= deadline:
                break
            time.sleep(POPUP_READY_POLL_INTERVAL_S)
            attempt += 1

        if not texts:
            texts = _collect_texts(popup)
        joined_text = " | ".join(texts)
        if not status_text and joined_text:
            status_text = joined_text

        status = classify_result(status_text)
        if amount is None and status == GrabStatus.SUCCESS:
            amount = parse_amount(joined_text)
        return GrabResult(
            status=status,
            amount=amount,
            raw_text=status_text,
            latency_ms=0,
            popup_class=popup_class,
            has_price=price_node is not None,
            has_status=status_node is not None,
            text_count=len(texts),
        )

    def close(self, window: WindowInfo, popup: Any, *, wait: bool = True) -> bool:
        """关闭结果弹窗。

        ``wait=False`` 只发出关闭动作就返回，不等弹窗消失：实测弹窗打开期间消息
        列表仍可正常扫描，把“等消失”的约 0.5 秒从领取热路径上挪走，由调用方在
        下一次动作前确认（``find_popup``）并兜底。
        """
        # 最小化窗口里的结果弹窗不暴露关闭按钮；短暂恢复窗口让 QQ 完成布局，
        # 弹窗通常会随恢复自动消失。处理完后恢复最小化，避免改变用户窗口状态。
        minimized = is_minimized(window.hwnd)
        if minimized:
            show_window(window.hwnd)
            time.sleep(0.6)
        try:
            if not self._alive(popup):
                # 结果弹窗可能已自动关闭；无需再找关闭按钮。
                return True

            close_icon = find_descendant(
                popup,
                lambda node: CLOSE_ICON_CLASS in (node.ClassName or ""),
                max_depth=6,
            )
            if close_icon is None:
                # 部分 QQ 版本的结果弹窗使用普通“关闭”按钮，类名不含 close-icon。
                close_icon = find_descendant(
                    popup,
                    lambda node: node.ControlTypeName == "ButtonControl"
                    and "close" in (node.ClassName or "").lower(),
                    max_depth=8,
                )
            if close_icon is None:
                close_icon = find_descendant(
                    window.control,
                    lambda node: CLOSE_ICON_CLASS in (node.ClassName or ""),
                    max_depth=30,
                )
            if close_icon is None:
                return False
            pattern = close_icon.GetPattern(auto.PatternId.InvokePattern)
            if pattern is None:
                return False
            try:
                pattern.Invoke()
            except Exception:
                return False
            if not wait:
                return True
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                # 只对已知弹窗做存在性判定，避免每 100ms 一次全窗搜索。
                if not self._alive(popup):
                    return True
                time.sleep(0.1)
            return False
        finally:
            if minimized:
                minimize_window(window.hwnd)

    def card_state(self, window: WindowInfo, candidate: Candidate) -> CardState | None:
        try:
            row = self._find_row(window, candidate)
        except ActionError:
            return None
        card = find_descendant(
            row,
            lambda node: CARD_CLASS in (node.ClassName or ""),
            max_depth=8,
        )
        if card is None:
            return None
        return parse_card_name(card.Name or "").state

    def scroll_to_bottom(self, viewport: tuple[int, int, int, int]) -> bool:
        """在消息列表可视区中心向下滚轮，仅用于回到列表底部，不向上翻历史。"""
        left, top, right, bottom = viewport
        center_x = (left + right) // 2
        center_y = (top + bottom) // 2
        notches = self.config.action.scroll_notches
        delta = (-WHEEL_DELTA) & 0xFFFFFFFF
        inputs = (_INPUT * notches)()
        for index in range(notches):
            inputs[index].type = INPUT_MOUSE
            inputs[index].union.mi = _MOUSEINPUT(
                0, 0, delta, MOUSEEVENTF_WHEEL, 0, 0
            )
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SendInput.argtypes = [
            wintypes.UINT,
            ctypes.POINTER(_INPUT),
            ctypes.c_int,
        ]
        user32.SendInput.restype = wintypes.UINT
        origin = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(origin))
        user32.SetCursorPos(center_x, center_y)
        try:
            sent = user32.SendInput(notches, inputs, ctypes.sizeof(_INPUT))
        finally:
            user32.SetCursorPos(origin.x, origin.y)
        return sent == notches
