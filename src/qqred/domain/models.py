"""领域模型：不依赖 UIA、UI/WebView 或 Win32 类型。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

Rect = tuple[int, int, int, int]


class CardState(StrEnum):
    UNOPENED = "unopened"
    OPENED = "opened"
    FINISHED = "finished"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


class CardType(StrEnum):
    NORMAL = "normal"        # 普通红包
    LUCKY = "lucky"          # 拼手气红包
    EXCLUSIVE = "exclusive"  # 专属红包
    VOICE = "voice"          # 语音红包
    PASSWORD = "password"    # 口令红包
    UNKNOWN = "unknown"


class GrabStatus(StrEnum):
    SUCCESS = "success"
    ALREADY_TAKEN = "already_taken"
    FINISHED = "finished"
    EXPIRED = "expired"
    SKIPPED = "skipped"
    NETWORK_ERROR = "network_error"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Candidate:
    session_id: str
    account_scope: str
    message_key: str
    message_row_id: str | None
    row_index: int | None
    row_count: int | None
    sender: str | None
    time_text: str | None
    card_text: str
    title: str | None
    state: CardState
    card_type: CardType
    confidence: float
    identity_stable: bool
    bbox: Rect | None
    first_seen: datetime
    last_seen: datetime
    adapter: str
    adapter_version: str
    group_name: str | None = None


@dataclass(frozen=True)
class HealthReport:
    ok: bool
    reason: str | None
    rows: int
    visible_rows: int


@dataclass(frozen=True)
class ScanResult:
    candidates: list[Candidate]
    rows: int
    visible_rows: int
    viewport: Rect | None
    at_bottom: bool | None
    elapsed_ms: float


@dataclass(frozen=True)
class GrabResult:
    status: GrabStatus
    amount: Decimal | None
    raw_text: str | None
    latency_ms: int


class PerceptionError(RuntimeError):
    """感知失败；reason 是稳定的机器可读原因码。"""

    def __init__(self, reason: str, message: str | None = None) -> None:
        super().__init__(message or reason)
        self.reason = reason


class ActionError(RuntimeError):
    """动作失败；reason 是稳定的机器可读原因码。"""

    def __init__(self, reason: str, message: str | None = None) -> None:
        super().__init__(message or reason)
        self.reason = reason
