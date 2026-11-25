"""把运行协调器放进 QThread：信号回传日志/事件，不直接操作控件。"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import comtypes
from PySide6.QtCore import QThread, Signal

from qqred.adapters.attempt_store import AttemptStore
from qqred.adapters.jsonl_log import JsonlLogger
from qqred.adapters.single_instance import AlreadyRunning, acquire, release
from qqred.adapters.uia_action import UiaAction
from qqred.adapters.uia_perception import UiaPerception
from qqred.app.coordinator import ObserveRunner
from qqred.app.grab import GrabRunner
from qqred.config import Config
from qqred.domain.models import Candidate, GrabStatus
from qqred.gui.paths import resolve_data_dir


@dataclass
class ApprovalRequest:
    """人工确认请求：worker 等待 GUI 在主线程填写结果。"""

    candidate: Candidate
    result: bool = False
    done: threading.Event = field(default_factory=threading.Event)


class RunnerWorker(QThread):
    line = Signal(str)
    event = Signal(dict)
    approval_requested = Signal(object)
    finished_with = Signal(int)

    def __init__(self, config: Config, config_path: Path, parent=None) -> None:
        super().__init__(parent)
        self.config = config.model_copy(deep=True)
        self.config_path = Path(config_path)
        self._runner: ObserveRunner | None = None
        self._stop_flag = threading.Event()
        self._pending: ApprovalRequest | None = None
        self._pending_lock = threading.Lock()

    def stop(self) -> None:
        self._stop_flag.set()
        with self._pending_lock:
            pending = self._pending
        if pending is not None:
            pending.result = False
            pending.done.set()
        runner = self._runner
        if runner is not None:
            runner.stop()
        self.requestInterruption()

    def _approve(self, candidate: Candidate) -> bool:
        request = ApprovalRequest(candidate=candidate)
        with self._pending_lock:
            self._pending = request
        self.approval_requested.emit(request)
        while not request.done.wait(0.2):
            if self._stop_flag.is_set():
                break
        with self._pending_lock:
            self._pending = None
        return bool(request.result)

    def run(self) -> None:
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        code = 1
        try:
            code = self._run_session()
        except Exception as exc:
            self.line.emit(f"[错误] {type(exc).__name__}: {exc}")
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
        self.finished_with.emit(code)

    def _run_session(self) -> int:
        if self._stop_flag.is_set():
            return 0
        try:
            acquire(f"MoneyCliker-{self.config.session.id}")
        except AlreadyRunning:
            self.line.emit("已有同会话实例在运行；请先停止另一个 Money_cliker 进程。")
            return 2
        except OSError as exc:
            self.line.emit(f"单实例检查失败: {exc}")
            return 2

        store: AttemptStore | None = None
        try:
            data_dir = resolve_data_dir(self.config, self.config_path)
            run_id = uuid.uuid4().hex[:12]
            logger = JsonlLogger(
                data_dir,
                run_id,
                self.config.session.id,
                sink=self.event.emit,
            )
            perception = UiaPerception(self.config)
            action: UiaAction | None = None
            grab_runner: GrabRunner | None = None

            if self.config.app.mode in ("assist", "automatic"):
                store = AttemptStore(data_dir / "attempts.sqlite3")
                recovered = store.mark_pending_unknown()
                if recovered:
                    logger.log("attempt_recovered", count=recovered)
                    self.line.emit(
                        f"已将 {recovered} 条未完成的尝试标记为 unknown，不自动重试。"
                    )
                if self.config.app.mode == "automatic":
                    unknown = store.count_status(GrabStatus.UNKNOWN)
                    if unknown:
                        self.line.emit(
                            f"存在 {unknown} 条未复核的 unknown 尝试，拒绝启动 automatic。"
                        )
                        return 2
                action = UiaAction(self.config)
                grab_runner = GrabRunner(
                    self.config,
                    perception,
                    action,
                    store,
                    logger,
                    reporter=self.line.emit,
                )

            runner = ObserveRunner(
                self.config,
                perception,
                logger,
                run_id,
                grab_runner=grab_runner,
                action=action,
                reporter=self.line.emit,
                approver=self._approve if self.config.app.mode == "assist" else None,
            )
            self._runner = runner
            if self._stop_flag.is_set():
                return 0
            return runner.run()
        finally:
            self._runner = None
            if store is not None:
                store.close()
            release()
