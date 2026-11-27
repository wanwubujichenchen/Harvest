"""JSONL 事件日志。"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable


class JsonlLogger:
    def __init__(
        self,
        data_dir: Path,
        run_id: str,
        session_id: str,
        sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.session_id = session_id
        self.sink = sink
        self.failed = False
        stamp = datetime.now().strftime("%Y%m%d")
        self.path = self.data_dir / f"events-{stamp}.jsonl"

    def reopen(self, data_dir: Path) -> None:
        """切换日志目录（迁移期间由暂停中的运行线程调用）。"""
        target = Path(data_dir)
        target.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d")
        self.data_dir = target
        self.path = target / f"events-{stamp}.jsonl"
        self.failed = False

    def log(self, event: str, **fields: Any) -> None:
        record = {
            "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "run_id": self.run_id,
            "session_id": self.session_id,
            "event": event,
            **fields,
        }
        line = json.dumps(record, ensure_ascii=False, default=str)
        try:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError as exc:
            self.failed = True
            print(f"[日志失败] {event}: {exc}", file=sys.stderr)
        if self.sink is not None:
            try:
                self.sink(record)
            except Exception:
                pass
