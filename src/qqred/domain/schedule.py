"""定时运行的时间段计算：周 1-7、多区间、跨天区间。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable

WEEKDAY_NAMES = {
    1: "周一",
    2: "周二",
    3: "周三",
    4: "周四",
    5: "周五",
    6: "周六",
    7: "周日",
}

_RANGE_PATTERN = re.compile(
    r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$"
)


@dataclass(frozen=True)
class TimeRange:
    start: time
    end: time
    text: str

    @property
    def cross_midnight(self) -> bool:
        return self.end <= self.start

    def start_at(self, day: date) -> datetime:
        return datetime.combine(day, self.start)

    def end_at(self, day: date) -> datetime:
        end = datetime.combine(day, self.end)
        if self.cross_midnight:
            end += timedelta(days=1)
        return end


@dataclass(frozen=True)
class ScheduleWindow:
    start: datetime
    end: datetime
    label: str

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


def parse_range(text: str) -> TimeRange:
    match = _RANGE_PATTERN.match(text or "")
    if not match:
        raise ValueError(f"时间段格式应为 HH:MM-HH:MM: {text!r}")
    start_hour, start_minute, end_hour, end_minute = (
        int(item) for item in match.groups()
    )
    if start_hour > 23 or end_hour > 23 or start_minute > 59 or end_minute > 59:
        raise ValueError(f"时间段超出 24 小时范围: {text!r}")
    if (start_hour, start_minute) == (end_hour, end_minute):
        raise ValueError(f"时间段起止不能相同: {text!r}")
    return TimeRange(
        start=time(start_hour, start_minute),
        end=time(end_hour, end_minute),
        text=text.strip(),
    )


def normalize_days(days: Iterable[int]) -> list[int]:
    result = sorted({int(day) for day in days})
    for day in result:
        if day < 1 or day > 7:
            raise ValueError(f"星期取值应为 1-7（周一至周日）: {day}")
    return result


def describe_days(days: Iterable[int]) -> str:
    values = normalize_days(days)
    if not values:
        return "未选择"
    if values == list(range(1, 8)):
        return "每天"
    if values == [1, 2, 3, 4, 5]:
        return "工作日"
    if values == [6, 7]:
        return "周末"
    return "、".join(WEEKDAY_NAMES[day] for day in values)


def describe_ranges(ranges: Iterable[str]) -> str:
    values = [item for item in ranges if item]
    return "、".join(values) if values else "未设置"


class SchedulePlan:
    """按配置计算当前/下一个运行窗口；只依赖本地时间，便于测试。"""

    def __init__(self, days: Iterable[int], ranges: Iterable[str]) -> None:
        self.days = normalize_days(days)
        self.ranges = [parse_range(text) for text in ranges]

    @property
    def empty(self) -> bool:
        return not self.days or not self.ranges

    def windows_on(self, day: date) -> list[ScheduleWindow]:
        if day.isoweekday() not in self.days:
            return []
        windows = [
            ScheduleWindow(
                start=item.start_at(day),
                end=item.end_at(day),
                label=item.text,
            )
            for item in self.ranges
        ]
        return sorted(windows, key=lambda window: window.start)

    def active_window(self, now: datetime) -> ScheduleWindow | None:
        # 跨天区间可能从前一天开始，需要同时检查昨天。
        for day in (now.date() - timedelta(days=1), now.date()):
            for window in self.windows_on(day):
                if window.contains(now):
                    return window
        return None

    def next_window(self, now: datetime) -> ScheduleWindow | None:
        for offset in range(0, 8):
            day = now.date() + timedelta(days=offset)
            for window in self.windows_on(day):
                if window.start > now:
                    return window
        return None

    def describe(self) -> str:
        return f"{describe_days(self.days)} · {describe_ranges(item.text for item in self.ranges)}"
