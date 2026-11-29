"""SQLite 运行与尝试记录：幂等领取、运行元数据与统计查询。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from qqred.domain.models import GrabStatus


@dataclass(frozen=True)
class AttemptRecord:
    message_key: str
    message_row_id: str | None
    run_id: str | None
    group_name: str | None
    account: str | None
    occurred_at: str
    finished_at: str | None
    input_issued: bool
    status: str | None
    amount: str | None
    error: str | None


def _amount(value: str | None) -> Decimal:
    if value is None:
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _run_duration_seconds(run) -> int:
    """运行时长；未结束的运行按当前时间计算。"""
    try:
        started = datetime.fromisoformat(run["started_at"])
        finished_value = run["finished_at"]
        finished = (
            datetime.fromisoformat(finished_value)
            if finished_value
            else datetime.now()
        )
        return max(0, int((finished - started).total_seconds()))
    except (KeyError, TypeError, ValueError):
        return 0


class AttemptStore:
    """schema v2：runs 记录每次运行，attempts 增加运行/群聊/账号/时间字段。

    v1 的 attempts 表（没有 run_id/group_name）会在首次打开时归档为
    ``attempts_legacy_v1``，不参与新的按群统计；原始文件建议由用户另行备份。
    """

    SCHEMA_VERSION = 3

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        tables = {
            row["name"]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "attempts" in tables:
            columns = {
                row["name"]
                for row in self.connection.execute("PRAGMA table_info(attempts)")
            }
            required = {
                "run_id",
                "group_name",
                "account",
                "occurred_at",
                "finished_at",
            }
            if not required.issubset(columns):
                if "attempts_legacy_v1" in tables:
                    self.connection.execute("DROP TABLE attempts")
                else:
                    self.connection.execute(
                        "ALTER TABLE attempts RENAME TO attempts_legacy_v1"
                    )

        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                mode TEXT NOT NULL,
                status TEXT,
                scan_count INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS attempts (
                message_key TEXT PRIMARY KEY,
                message_row_id TEXT,
                run_id TEXT,
                group_name TEXT,
                account TEXT,
                occurred_at TEXT NOT NULL,
                finished_at TEXT,
                input_issued INTEGER NOT NULL DEFAULT 0,
                status TEXT,
                amount TEXT,
                error TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_attempts_run
                ON attempts(run_id);
            CREATE INDEX IF NOT EXISTS idx_attempts_group
                ON attempts(group_name);
            CREATE INDEX IF NOT EXISTS idx_attempts_occurred
                ON attempts(occurred_at);
            """
        )
        run_columns = {
            row["name"]
            for row in self.connection.execute("PRAGMA table_info(runs)")
        }
        if "scan_count" not in run_columns:
            self.connection.execute(
                "ALTER TABLE runs ADD COLUMN scan_count INTEGER NOT NULL DEFAULT 0"
            )
        self.connection.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")
        self.connection.commit()

    # ---------- 运行 ----------
    def start_run(
        self,
        run_id: str,
        mode: str,
        *,
        started_at: datetime | None = None,
    ) -> None:
        started = (started_at or datetime.now()).isoformat(timespec="seconds")
        self.connection.execute(
            """
            INSERT OR REPLACE INTO runs
                (run_id, started_at, mode, status)
            VALUES (?, ?, ?, 'running')
            """,
            (run_id, started, mode),
        )
        self.connection.commit()

    def finish_run(
        self,
        run_id: str,
        status: str,
        *,
        finished_at: datetime | None = None,
    ) -> None:
        finished = (finished_at or datetime.now()).isoformat(timespec="seconds")
        self.connection.execute(
            "UPDATE runs SET status = ?, finished_at = ? WHERE run_id = ?",
            (status, finished, run_id),
        )
        self.connection.commit()

    def increment_scan(self, run_id: str, count: int = 1) -> None:
        self.connection.execute(
            """
            UPDATE runs
            SET scan_count = COALESCE(scan_count, 0) + ?
            WHERE run_id = ?
            """,
            (max(0, int(count)), run_id),
        )
        self.connection.commit()

    def get_run(self, run_id: str) -> dict | None:
        row = self.connection.execute(
            "SELECT * FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    def latest_run_id(self) -> str | None:
        row = self.connection.execute(
            "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        if row is not None:
            return row["run_id"]
        row = self.connection.execute(
            """
            SELECT run_id FROM attempts
            WHERE run_id IS NOT NULL
            ORDER BY occurred_at DESC LIMIT 1
            """
        ).fetchone()
        return row["run_id"] if row is not None else None

    def recent_runs(self, limit: int = 20) -> list[dict]:
        rows = self.connection.execute(
            "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(row) for row in rows]

    # ---------- 尝试 ----------
    def get(self, message_key: str) -> AttemptRecord | None:
        row = self.connection.execute(
            "SELECT * FROM attempts WHERE message_key = ?", (message_key,)
        ).fetchone()
        if row is None:
            return None
        return AttemptRecord(
            message_key=row["message_key"],
            message_row_id=row["message_row_id"],
            run_id=row["run_id"],
            group_name=row["group_name"],
            account=row["account"],
            occurred_at=row["occurred_at"],
            finished_at=row["finished_at"],
            input_issued=bool(row["input_issued"]),
            status=row["status"],
            amount=row["amount"],
            error=row["error"],
        )

    def has_attempt(self, message_key: str) -> bool:
        return self.get(message_key) is not None

    def start(
        self,
        message_key: str,
        message_row_id: str | None,
        *,
        run_id: str | None = None,
        group_name: str | None = None,
        account: str | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        occurred = (occurred_at or datetime.now()).isoformat(timespec="seconds")
        self.connection.execute(
            """
            INSERT OR IGNORE INTO attempts
                (message_key, message_row_id, run_id, group_name, account,
                 occurred_at, input_issued, status)
            VALUES (?, ?, ?, ?, ?, ?, 0, NULL)
            """,
            (
                message_key,
                message_row_id,
                run_id,
                group_name,
                account,
                occurred,
            ),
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
            SET status = ?, amount = ?, error = ?, finished_at = ?
            WHERE message_key = ?
            """,
            (
                status.value,
                str(amount) if amount is not None else None,
                error,
                datetime.now().isoformat(timespec="seconds"),
                message_key,
            ),
        )
        self.connection.commit()

    def mark_pending_unknown(self) -> int:
        cursor = self.connection.execute(
            """
            UPDATE attempts
            SET status = ?, error = 'recovered_pending', finished_at = ?
            WHERE input_issued = 1 AND status IS NULL
            """,
            (
                GrabStatus.UNKNOWN.value,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        self.connection.commit()
        return cursor.rowcount

    def count_status(self, status: GrabStatus) -> int:
        row = self.connection.execute(
            "SELECT COUNT(*) FROM attempts WHERE status = ?",
            (status.value,),
        ).fetchone()
        return int(row[0]) if row else 0

    # ---------- 统计 ----------
    def stats(self, run_id: str | None = None) -> dict:
        """返回汇总与按群统计；run_id 为空表示总计。"""
        if run_id:
            rows = self.connection.execute(
                """
                SELECT group_name, status, amount, occurred_at
                FROM attempts WHERE run_id = ?
                ORDER BY occurred_at
                """,
                (run_id,),
            ).fetchall()
        else:
            rows = self.connection.execute(
                """
                SELECT group_name, status, amount, occurred_at
                FROM attempts ORDER BY occurred_at
                """
            ).fetchall()

        summary = {
            "attempt_count": 0,
            "success_count": 0,
            "unknown_count": 0,
            "other_count": 0,
            "amount": "0.00",
            "last_at": None,
            "scan_count": 0,
            "duration_seconds": 0,
        }
        total_amount = Decimal("0")
        groups: dict[str, dict] = {}

        for row in rows:
            status = row["status"]
            # 自己发送的红包详情页不参与统计，只保留日志与去重记录。
            if status == GrabStatus.SELF_PACKET.value:
                continue
            occurred_at = row["occurred_at"]
            group_name = row["group_name"] or "历史记录"
            group = groups.setdefault(
                group_name,
                {
                    "group_name": group_name,
                    "attempt_count": 0,
                    "success_count": 0,
                    "amount": Decimal("0"),
                    "last_at": None,
                },
            )
            summary["attempt_count"] += 1
            group["attempt_count"] += 1
            if occurred_at and (
                group["last_at"] is None or occurred_at > group["last_at"]
            ):
                group["last_at"] = occurred_at
            if occurred_at and (
                summary["last_at"] is None or occurred_at > summary["last_at"]
            ):
                summary["last_at"] = occurred_at

            if status == GrabStatus.SUCCESS.value:
                value = _amount(row["amount"])
                summary["success_count"] += 1
                total_amount += value
                group["success_count"] += 1
                group["amount"] += value
            elif status == GrabStatus.UNKNOWN.value:
                summary["unknown_count"] += 1
            elif status is not None:
                summary["other_count"] += 1

        summary["amount"] = f"{total_amount:.2f}"
        if run_id:
            run = self.get_run(run_id)
            if run:
                summary["scan_count"] = int(run["scan_count"] or 0)
                summary["duration_seconds"] = _run_duration_seconds(run)
        else:
            runs = self.connection.execute(
                "SELECT started_at, finished_at, scan_count FROM runs"
            ).fetchall()
            summary["scan_count"] = sum(
                int(row["scan_count"] or 0) for row in runs
            )
            summary["duration_seconds"] = sum(
                _run_duration_seconds(row) for row in runs
            )
        group_list = []
        for group in groups.values():
            group["amount"] = f"{group['amount']:.2f}"
            group_list.append(group)
        group_list.sort(
            key=lambda item: (-item["success_count"], item["group_name"])
        )
        return {"summary": summary, "groups": group_list}

    def close(self) -> None:
        self.connection.close()
