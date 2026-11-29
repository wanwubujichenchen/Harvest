"""后台运行线程：复用 CLI 协调器，把日志/事件回传给 WebUI。"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

# pyrefly: ignore[missing-import]
import comtypes

from qqred.adapters.attempt_store import AttemptStore
from qqred.adapters.jsonl_log import JsonlLogger
from qqred.adapters.single_instance import AlreadyRunning, acquire, release
from qqred.adapters.uia_action import UiaAction
from qqred.adapters.uia_cache import UiaElementCache
from qqred.adapters.uia_perception import UiaPerception
from qqred.app.coordinator import ObserveRunner
from qqred.app.grab import GrabRunner
from qqred.config import Config
from qqred.domain.models import Candidate, GrabStatus
from qqred.webui.paths import resolve_data_dir, resolve_log_dir


class RunnerThread(threading.Thread):
    def __init__(
        self,
        config: Config,
        config_path: Path,
        *,
        on_line: Callable[[str], None],
        on_event: Callable[[dict[str, Any]], None],
        approver: Callable[[Candidate], bool] | None = None,
    ) -> None:
        super().__init__(name="qqred-runner", daemon=True)
        self.config = config.model_copy(deep=True)
        self.config_path = Path(config_path)
        self._on_line = on_line
        self._on_event = on_event
        self._approver = approver
        self._runner: ObserveRunner | None = None
        self._stop_flag = threading.Event()

    def stop(self) -> None:
        self._stop_flag.set()
        runner = self._runner
        if runner is not None:
            runner.stop()

    def pause(self) -> None:
        runner = self._runner
        if runner is not None:
            runner.pause()

    def wait_paused(self, timeout: float) -> bool:
        runner = self._runner
        return runner is not None and runner.wait_paused(timeout)

    def resume(self) -> None:
        runner = self._runner
        if runner is not None:
            runner.resume()

    def update_log_dir(self, path: Path) -> None:
        runner = self._runner
        if runner is not None:
            runner.logger.reopen(path)

    def run(self) -> None:
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        code = 1
        try:
            code = self._run_session()
        except Exception as exc:
            self._on_line(f"[错误] {type(exc).__name__}: {exc}")
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
            self._on_event({"event": "runner_exit", "code": code})

    def _run_session(self) -> int:
        if self._stop_flag.is_set():
            return 0
        try:
            acquire(f"MoneyCliker-{self.config.session.id}")
        except AlreadyRunning:
            self._on_line("已有同会话实例在运行；请先停止另一个 Harvest 进程。")
            return 2
        except OSError as exc:
            self._on_line(f"单实例检查失败: {exc}")
            return 2

        store: AttemptStore | None = None
        run_id = ""
        run_recorded = False
        run_status = "failed"
        try:
            data_dir = resolve_data_dir(self.config, self.config_path)
            log_dir = resolve_log_dir(self.config, self.config_path)
            run_id = uuid.uuid4().hex[:12]
            logger = JsonlLogger(
                log_dir,
                run_id,
                self.config.session.id,
                sink=self._on_event,
            )
            try:
                store = AttemptStore(data_dir / "attempts.sqlite3")
            except (OSError, sqlite3.Error) as exc:
                self._on_line(f"尝试/运行记录不可用: {exc}")
                return 2

            recovered = store.mark_pending_unknown()
            if recovered:
                logger.log("attempt_recovered", count=recovered)
                self._on_line(
                    f"已将 {recovered} 条未完成的尝试标记为 unknown，不自动重试。"
                )
            if self.config.app.mode == "automatic":
                unknown = store.count_status(GrabStatus.UNKNOWN)
                if unknown:
                    self._on_line(
                        f"存在 {unknown} 条未复核的 unknown 尝试，拒绝启动 automatic。"
                    )
                    return 2

            store.start_run(run_id, self.config.app.mode)
            run_recorded = True
            element_cache = UiaElementCache()
            perception = UiaPerception(self.config, element_cache)
            action: UiaAction | None = None
            grab_runner: GrabRunner | None = None

            if self.config.app.mode in ("assist", "automatic"):
                action = UiaAction(self.config, element_cache)
                grab_runner = GrabRunner(
                    self.config,
                    perception,
                    action,
                    store,
                    logger,
                    reporter=self._on_line,
                    run_id=run_id,
                    account=(
                        self.config.session.self_name
                        or self.config.session.account_scope
                    ),
                )

            runner = ObserveRunner(
                self.config,
                perception,
                logger,
                run_id,
                grab_runner=grab_runner,
                action=action,
                reporter=self._on_line,
                approver=self._approver if self.config.app.mode == "assist" else None,
            )
            self._runner = runner
            if self._stop_flag.is_set():
                run_status = "stopped"
                return 0
            code = runner.run()
            if self._stop_flag.is_set():
                run_status = "stopped"
            elif code == 0:
                run_status = "success"
            else:
                run_status = "failed"
            return code
        finally:
            self._runner = None
            if store is not None:
                if run_recorded:
                    try:
                        store.finish_run(run_id, run_status)
                    except (sqlite3.Error, OSError) as exc:
                        self._on_line(f"运行记录收尾失败: {exc}")
                store.close()
            release()
