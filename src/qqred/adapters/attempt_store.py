"""SQLite 尝试记录：保证同一红包只尝试一次，并恢复中断的输入。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from qqred.domain.models import GrabStatus


@dataclass(frozen=True)
class AttemptRecord:
    message_key: str
    message_row_id: str | None
    started_at: str
    input_issued: bool
    status: str | None
    amount: str | None
    error: str | None


class AttemptStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS attempts (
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
        self.connection.commit()

    def get(self, message_key: str) -> AttemptRecord | None:
        row = self.connection.execute(
            "SELECT * FROM attempts WHERE message_key = ?", (message_key,)
        ).fetchone()
        if row is None:
            return None
        return AttemptRecord(
            message_key=row["message_key"],
            message_row_id=row["message_row_id"],
            started_at=row["started_at"],
            input_issued=bool(row["input_issued"]),
            status=row["status"],
            amount=row["amount"],
            error=row["error"],
        )

    def has_attempt(self, message_key: str) -> bool:
        return self.get(message_key) is not None

    def start(self, message_key: str, message_row_id: str | None) -> None:
        self.connection.execute(
            """
            INSERT OR IGNORE INTO attempts
                (message_key, message_row_id, started_at, input_issued, status)
            VALUES (?, ?, ?, 0, NULL)
            """,
            (message_key, message_row_id, datetime.now().isoformat(timespec="seconds")),
        )
        self.connection.commit()

    def mark_input_issued(self, message_key: str) -> None:
        self.connection.execute(
            "UPDATE attempts SET input_issued = 1 WHERE message_key = ?",
            (message_key,),
        )
        self.connection.commit()

    def finish(
        self,
        message_key: str,
        status: GrabStatus,
        *,
        amount: Decimal | None = None,
        error: str | None = None,
    ) -> None:
        self.connection.execute(
            """
            UPDATE attempts
            SET status = ?, amount = ?, error = ?
            WHERE message_key = ?
            """,
            (
                status.value,
                str(amount) if amount is not None else None,
                error,
                message_key,
            ),
        )
        self.connection.commit()

    def mark_pending_unknown(self) -> int:
        cursor = self.connection.execute(
            """
            UPDATE attempts
            SET status = ?, error = 'recovered_pending'
            WHERE input_issued = 1 AND status IS NULL
            """,
            (GrabStatus.UNKNOWN.value,),
        )
        self.connection.commit()
        return cursor.rowcount

    def count_status(self, status: GrabStatus) -> int:
        row = self.connection.execute(
            "SELECT COUNT(*) FROM attempts WHERE status = ?",
            (status.value,),
        ).fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        self.connection.close()
