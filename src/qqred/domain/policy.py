"""纯领域策略：类型/状态解析、去重键、可见性与置信度。"""

from __future__ import annotations

import hashlib
import re
from collections import deque
from dataclasses import dataclass
from datetime import datetime

from qqred.domain.models import CardState, CardType, GrabStatus, Rect

TYPE_LABELS: dict[str, CardType] = {
    "普通红包": CardType.NORMAL,
    "拼手气红包": CardType.LUCKY,
    "专属红包": CardType.EXCLUSIVE,
    "语音红包": CardType.VOICE,
    "口令红包": CardType.PASSWORD,
}

STATE_MARKERS: tuple[tuple[str, CardState], ...] = (
    ("已被领取", CardState.OPENED),
    ("已领取", CardState.OPENED),
    ("已被领完", CardState.FINISHED),
    ("已领完", CardState.FINISHED),
    ("已过期", CardState.EXPIRED),
)

_WHITESPACE = re.compile(r"[\s\u200b]+")


@dataclass(frozen=True)
class CardNameInfo:
    raw: str
    card_type: CardType
    state: CardState
    title: str | None


def parse_card_name(name: str) -> CardNameInfo:
    """解析卡片可访问名称，例如 `普通红包,恭喜发财,已领取`。"""
    raw = (name or "").strip()
    normalized = raw.replace("，", ",")
    segments = [segment.strip() for segment in normalized.split(",") if segment.strip()]
    label = segments[0] if segments else ""
    card_type = TYPE_LABELS.get(label, CardType.UNKNOWN)

    state = CardState.UNOPENED
    for marker, candidate_state in STATE_MARKERS:
        if marker in normalized:
            state = candidate_state
            break

    title_parts = [
        segment
        for segment in segments[1:]
        if not any(marker in segment for marker, _ in STATE_MARKERS)
    ]
    title = ",".join(title_parts) if title_parts else None
    return CardNameInfo(raw=raw, card_type=card_type, state=state, title=title)


def normalize_card_text(text: str) -> str:
    return _WHITESPACE.sub("", text or "")


def make_message_key(
    *,
    account_scope: str,
    session_id: str,
    row_id: str | None,
    sender: str | None,
    card_text: str,
    ordinal: int,
) -> str:
    if row_id:
        raw = f"{account_scope}|{session_id}|row:{row_id}"
    else:
        raw = (
            f"{account_scope}|{session_id}|{sender or ''}|"
            f"{normalize_card_text(card_text)}|{ordinal}"
        )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def rect_visible(rect: Rect | None, viewport: Rect | None) -> bool:
    if rect is None or viewport is None:
        return False
    left, top, right, bottom = rect
    vleft, vtop, vright, vbottom = viewport
    return left < vright and right > vleft and top < vbottom and bottom > vtop


def status_from_card_state(state: CardState | None) -> GrabStatus | None:
    """把点击后的卡片状态映射为领取结论。

    卡片 Name 是点击后的结构事实，比弹窗文案稳定：文案读不懂时用它兜底，
    避免“已经被别人抢光”被当成未知状态而中断运行。
    """
    if state is CardState.OPENED:
        return GrabStatus.ALREADY_TAKEN
    if state is CardState.FINISHED:
        return GrabStatus.FINISHED
    if state is CardState.EXPIRED:
        return GrabStatus.EXPIRED
    return None


def candidate_confidence(
    *, row_id: str | None, type_known: bool, state_known: bool
) -> float:
    if row_id and type_known and state_known:
        return 1.0
    if row_id and type_known:
        return 0.9
    if type_known:
        return 0.6
    return 0.3


def is_recent_row(
    row_index: int | None, row_count: int | None, fresh_row_window: int
) -> bool:
    if row_index is None or row_count is None:
        return False
    return row_index >= max(0, row_count - fresh_row_window)


def should_skip_self(
    sender: str | None, self_name: str | None, skip_self: bool
) -> bool:
    if not skip_self or not self_name or not sender:
        return False
    return sender.strip() == self_name.strip()


def _minutes_since_midnight(value: str) -> int:
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def in_quiet_hours(now: datetime, ranges: list[str]) -> bool:
    current = now.hour * 60 + now.minute
    for item in ranges:
        start_text, end_text = item.split("-")
        start = _minutes_since_midnight(start_text)
        end = _minutes_since_midnight(end_text)
        if start == end:
            return True
        if start < end:
            if start <= current < end:
                return True
        elif current >= start or current < end:
            return True
    return False


class ActionBudget:
    """每小时/每日动作上限（0 表示不限制）、冷却和静默时段。"""

    def __init__(
        self,
        *,
        max_per_hour: int,
        cooldown_seconds: int,
        quiet_hours: list[str],
        max_per_day: int = 0,
    ) -> None:
        self.max_per_hour = max_per_hour
        self.max_per_day = max_per_day
        self.cooldown_seconds = cooldown_seconds
        self.quiet_hours = quiet_hours
        self._actions: deque[float] = deque()

    def check(self, now: datetime) -> str | None:
        if in_quiet_hours(now, self.quiet_hours):
            return "quiet_hours"
        now_ts = now.timestamp()
        while self._actions and self._actions[0] < now_ts - 86400:
            self._actions.popleft()
        if self.max_per_hour > 0:
            recent_hour = sum(1 for ts in self._actions if ts >= now_ts - 3600)
            if recent_hour >= self.max_per_hour:
                return "hourly_limit"
        if self.max_per_day > 0 and len(self._actions) >= self.max_per_day:
            return "daily_limit"
        if self._actions and now_ts - self._actions[-1] < self.cooldown_seconds:
            return "cooldown"
        return None

    def record(self, now: datetime) -> None:
        self._actions.append(now.timestamp())

