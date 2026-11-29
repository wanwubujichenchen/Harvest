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
    # 打开的是自己发送红包的领取详情页，无法领取；不计入统计，只保留日志与去重记录。
    SELF_PACKET = "self_packet"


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
    # 结果诊断：用于区分“文案未覆盖”和“读到了错误的弹窗”，不含正文。
    popup_class: str | None = None
    has_price: bool = False
    has_status: bool = False
    text_count: int = 0
    # True 表示打开的是自己发送红包的“领取详情”页，不是领取结果。
    detail_view: bool = False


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
