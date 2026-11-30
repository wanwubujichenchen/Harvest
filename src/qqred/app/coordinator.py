"""运行协调器：扫描、去重、过滤、记录，并按模式执行领取。"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from qqred.adapters.jsonl_log import JsonlLogger
from qqred.adapters.uia_action import UiaAction
from qqred.adapters.uia_perception import UiaPerception
from qqred.adapters.uia_windows import GroupWindow, GroupWindowDetector
from qqred.adapters.window import (
    WindowInfo,
    foreground_hwnd,
    is_foreground,
    is_minimized,
    last_input_age_ms,
    minimize_window,
    nudge_mouse,
    process_path,
    set_foreground,
    show_window,
)
from qqred.app.grab import GrabRunner
from qqred.app.qq import has_accessibility_flag, qq_processes
from qqred.config import Config
from qqred.domain.models import Candidate, CardState, CardType, PerceptionError, ScanResult
from qqred.domain.policy import (
    ActionBudget,
    is_recent_row,
    should_skip_self,
    status_from_card_state,
)

# 群窗口集合的刷新间隔；窗口拖出/关闭最多滞后该时长被发现。
_WINDOW_REFRESH_INTERVAL_S = 2.0
# 领取后延迟归还前台的时长，等结果弹窗与 QQ 激活稳定。
_RESTORE_DELAY_S = 0.35


@dataclass
class CandidateRecord:
    first_seen: datetime
    last_seen: datetime
    last_state: CardState
    last_type: CardType
    title: str | None
    sender: str | None
    message_row_id: str | None


class CandidateRegistry:
    def __init__(self, ttl_seconds: int) -> None:
        self.ttl_seconds = ttl_seconds
        self.records: dict[str, CandidateRecord] = {}

    def observe(self, candidate: Candidate) -> tuple[str | None, CandidateRecord]:
        record = self.records.get(candidate.message_key)
        if record is None:
            record = CandidateRecord(
                first_seen=candidate.first_seen,
                last_seen=candidate.last_seen,
                last_state=candidate.state,
                last_type=candidate.card_type,
                title=candidate.title,
                sender=candidate.sender,
                message_row_id=candidate.message_row_id,
            )
            self.records[candidate.message_key] = record
            return "candidate_discovered", record

        record.last_seen = candidate.last_seen
        if record.last_state != candidate.state or record.last_type != candidate.card_type:
            record.last_state = candidate.state
            record.last_type = candidate.card_type
            return "candidate_state_changed", record
        return None, record

    def prune(self, now: datetime) -> int:
        expired = [
            key
            for key, record in self.records.items()
            if (now - record.last_seen).total_seconds() > self.ttl_seconds
        ]
        for key in expired:
            self.records.pop(key, None)
        return len(expired)


def _hash_text(value: str | None) -> str | None:
    if value is None:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


class ObserveRunner:
    def __init__(
        self,
        config: Config,
        perception: UiaPerception,
        logger: JsonlLogger,
        run_id: str,
        grab_runner: GrabRunner | None = None,
        approved_keys: set[str] | None = None,
        non_interactive: bool = False,
        action: UiaAction | None = None,
        reporter: Callable[[str], None] | None = None,
        approver: Callable[[Candidate], bool] | None = None,
    ) -> None:
        self.config = config
        self.perception = perception
        self.logger = logger
        self.run_id = run_id
        self.registry = CandidateRegistry(config.policy.candidate_ttl_seconds)
        self.window: WindowInfo | None = None
        self.windows: list[GroupWindow] = []
        self._window_detector = GroupWindowDetector(
            config.platform.process_name, config.platform.window_class
        )
        self._window_signature: tuple[tuple[int, str, bool], ...] | None = None
        self._health_checked: set[int] = set()
        self._window_errors: dict[int, str] = {}
        self._last_no_window_log = 0.0
        self._last_bottom_log_by_hwnd: dict[int, float] = {}
        self._last_summary_by_hwnd: dict[int, float] = {}
        self._pending_scans = 0
        self._last_scan_flush = time.monotonic()
        self._last_qq_check = 0.0
        self._qq_state: tuple[bool, bool] | None = None
        self._qq_pids: set[int] = set()
        self._qq_online = True
        self._filtered_logged: dict[str, tuple[str, datetime]] = {}
        self.grab_runner = grab_runner
        self.action = action
        self._reporter = reporter or print
        self.approver = approver
        self._stop = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._paused = threading.Event()
        self._last_scroll_at = 0.0
        self._last_bottom_log = 0.0
        self._restore_hwnd: int | None = None
        self._focus_captured_at: float | None = None
        self._restore_pending_logged = False
        self._restore_deadline = 0.0
        self._restore_not_before = 0.0
        self._focus_hold_until = 0.0
        self._self_input_at = -999.0
        self._declined: set[str] = set()
        self._attempt_skipped: set[str] = set()
        # 领取结果不明确时只停止发动作，继续监测；卡片状态明确后自动恢复。
        self._actions_blocked: str | None = None
        self._blocked_candidate: Candidate | None = None
        self._block_next_probe = 0.0
        self._block_probe_deadline = 0.0
        self._exit_reason: str | None = None
        self.approved_keys = approved_keys or set()
        self.non_interactive = non_interactive
        self.action_budget = (
            ActionBudget(
                max_per_hour=config.policy.max_actions_per_hour,
                max_per_day=config.policy.max_actions_per_day,
                cooldown_seconds=config.policy.cooldown_seconds,
                quiet_hours=config.policy.quiet_hours,
            )
            if config.app.mode == "automatic"
            else None
        )
        self._auto_blocked: dict[str, tuple[str, datetime]] = {}

    def stop(self) -> None:
        """请求停止；循环在下一次检查点退出，供 GUI 停止按钮使用。"""
        self._stop.set()

    def pause(self) -> None:
        """请求暂停；运行线程会完成当前安全单元后在检查点停住。"""
        self._resume.clear()

    def resume(self) -> None:
        self._resume.set()

    def wait_paused(self, timeout: float) -> bool:
        return self._paused.wait(max(0.0, timeout))

    def _checkpoint(self) -> None:
        """日志迁移等操作的安全暂停点。"""
        if self._resume.is_set():
            return
        self._paused.set()
        try:
            while not self._resume.wait(0.2):
                if self._stop.is_set():
                    return
        finally:
            self._paused.clear()

    def _report(self, message: str = "") -> None:
        self._reporter(message)

    def _finish_reason(self) -> str:
        """运行终态原因；安全降级与审计失败不能被记成 completed。"""
        if self._exit_reason:
            return self._exit_reason
        if self._stop.is_set():
            return "stopped"
        return "completed"

    def _sleep(self, seconds: float) -> None:
        self._stop.wait(max(0.0, seconds))

    def _auto_reason(self, candidate: Candidate) -> str | None:
        if not self.config.policy.allow_automatic:
            return "automatic_disabled"
        if candidate.card_type not in self.config.policy.allowed_types:
            return "type"
        if candidate.state != CardState.UNOPENED:
            return "state"
        if not candidate.identity_stable:
            return "identity_unstable"
        if not is_recent_row(
            candidate.row_index,
            candidate.row_count,
            self.config.perception.fresh_row_window,
        ):
            return "stale_row"
        if candidate.confidence < self.config.policy.min_confidence:
            return "low_confidence"
        if self.config.perception.pause_on_user_active:
            age = last_input_age_ms()
            threshold = (
                self.config.action.auto_focus_idle_ms
                if self.config.session.window_mode == "independent_windows"
                else self.config.action.respect_user_input_ms
            )
            if age < threshold:
                return "user_active"
        if self.action_budget is None:
            return "no_budget"
        return self.action_budget.check(datetime.now())

    def _log_auto_blocked_once(self, candidate: Candidate, reason: str) -> None:
        previous = self._auto_blocked.get(candidate.message_key)
        if previous is not None and previous[0] == reason:
            return
        self._auto_blocked[candidate.message_key] = (reason, datetime.now())
        self.logger.log(
            "auto_blocked",
            message_key=candidate.message_key,
            reason=reason,
            card_type=candidate.card_type.value,
            state=candidate.state.value,
            group_name=candidate.group_name,
        )

    def _approve(self, candidate: Candidate) -> bool:
        if candidate.message_key in self.approved_keys:
            self._report(f"[已批准] message_key={candidate.message_key}")
            return True
        if self.approver is not None:
            try:
                return bool(self.approver(candidate))
            except Exception as exc:
                self.logger.log(
                    "approval_failed",
                    message_key=candidate.message_key,
                    message=str(exc),
                )
                return False
        if self.non_interactive:
            self._report(f"[跳过] 未批准的候选 message_key={candidate.message_key}")
            return False
        self._report()
        self._report("=" * 68)
        self._report(
            f"候选: {candidate.card_type.value} | {candidate.title or '<无标题>'} | "
            f"{candidate.state.value}"
        )
        self._report(
            f"发送者: {candidate.sender!r} | row_id: {candidate.message_row_id} | "
            f"rect: {candidate.bbox}"
        )
        self._report("=" * 68)
        try:
            answer = input("领取这个红包? [y/N]: ").strip().lower()
        except EOFError:
            return False
        return answer in {"y", "yes"}

    def _log_filtered_once(self, candidate: Candidate, reason: str) -> None:
        now = datetime.now()
        previous = self._filtered_logged.get(candidate.message_key)
        if previous is not None and previous[0] == reason:
            return
        self._filtered_logged[candidate.message_key] = (reason, now)
        self.logger.log(
            "candidate_filtered",
            message_key=candidate.message_key,
            reason=reason,
            card_type=candidate.card_type.value,
            state=candidate.state.value,
            group_name=candidate.group_name,
        )

    def _candidate_fields(self, candidate: Candidate, record: CandidateRecord | None = None) -> dict:
        store_text = self.config.privacy.store_message_text
        first_seen = record.first_seen if record else candidate.first_seen
        return {
            "group_name": candidate.group_name,
            "message_key": candidate.message_key,
            "message_row_id": candidate.message_row_id,
            "row_index": candidate.row_index,
            "row_count": candidate.row_count,
            "sender": candidate.sender if store_text else _hash_text(candidate.sender),
            "title": candidate.title if store_text else _hash_text(candidate.title),
            "title_len": len(candidate.title) if candidate.title else 0,
            "state": candidate.state.value,
            "card_type": candidate.card_type.value,
            "confidence": candidate.confidence,
            "identity_stable": candidate.identity_stable,
            "bbox": candidate.bbox,
            "first_seen": first_seen.isoformat(timespec="seconds"),
            "last_seen": candidate.last_seen.isoformat(timespec="seconds"),
            "adapter": candidate.adapter,
            "adapter_version": candidate.adapter_version,
        }

    def _log_candidate(self, event: str, candidate: Candidate, record: CandidateRecord) -> None:
        fields = self._candidate_fields(candidate, record)
        self.logger.log(event, **fields)
        state = candidate.state.value
        type_name = candidate.card_type.value
        title = candidate.title or "<无标题>"
        group_prefix = f"[{candidate.group_name}] " if candidate.group_name else ""
        self._report(
            f"{group_prefix}[{event}] {type_name} | {title} | {state} | "
            f"sender={candidate.sender!r} row_id={candidate.message_row_id} "
            f"rect={candidate.bbox} confidence={candidate.confidence:.2f}"
        )

    def _refresh_window(self) -> WindowInfo:
        self.window = self.perception.find_target()
        self.logger.log(
            "window_selected",
            pid=self.window.pid,
            hwnd=self.window.hwnd,
            title=self.window.title,
            class_name=self.window.class_name,
            rect=self.window.rect,
            process_path=process_path(self.window.pid),
        )
        self._report(
            f"目标窗口: pid={self.window.pid} hwnd={self.window.hwnd:#x} "
            f"title={self.window.title!r} rect={self.window.rect}"
        )
        return self.window

    def _health(
        self, window: WindowInfo | None = None, attempts: int = 3
    ) -> bool:
        target = window or self.window
        assert target is not None
        group_name = getattr(target, "group_name", None)
        report = None
        for attempt in range(attempts):
            report = self.perception.health_check(target)
            if report.ok:
                break
            if report.reason == "user_active" and attempt + 1 < attempts:
                time.sleep(0.8)
                continue
            break
        assert report is not None
        self.logger.log(
            "health_check",
            ok=report.ok,
            reason=report.reason,
            rows=report.rows,
            visible_rows=report.visible_rows,
            group_name=group_name,
        )
        prefix = f"[{group_name}] " if group_name else ""
        if report.ok:
            self._report(
                f"{prefix}健康检查通过: rows={report.rows} visible={report.visible_rows}"
            )
            return True
        self._report(
            f"{prefix}健康检查未通过: reason={report.reason} rows={report.rows} "
            f"visible={report.visible_rows}"
        )
        return False

    def _check_qq_status(self) -> str | None:
        """每 5 秒检查一次 QQ 状态；不可用时返回原因，由调用方停止运行。"""
        now = time.monotonic()
        if now - self._last_qq_check < 5.0:
            return None
        self._last_qq_check = now
        processes = qq_processes()
        pids = {process.pid for process in processes}
        accessible = has_accessibility_flag(processes)
        running = bool(processes)
        previous = self._qq_state
        previous_pids = self._qq_pids
        self._qq_state = (running, accessible)
        self._qq_pids = pids
        self._qq_online = running and accessible

        if not running:
            self.logger.log("qq_missing", pids=[])
            self._report(
                "[QQ] 未检测到 QQ 进程，本次运行已停止；请重新登录 QQ 后重新开始。"
            )
            return "qq_missing"
        if not accessible:
            self.logger.log(
                "qq_accessibility_lost",
                pids=sorted(pids),
            )
            self._report(
                "[QQ] QQ 正在运行但未带 --force-renderer-accessibility；"
                "本次运行已停止，请重启 QQ 后重新开始。"
            )
            return "qq_accessibility_lost"
        if previous is None:
            self.logger.log(
                "qq_status",
                pids=sorted(pids),
                accessibility=True,
            )
            self._report(f"[QQ] QQ 运行中，PID={sorted(pids)}，辅助功能已启用。")
        elif pids != previous_pids:
            self.logger.log("qq_restarted", pids=sorted(pids))
            self._report(
                f"[QQ] QQ 进程已变化，PID={sorted(pids)}；正在重新识别群窗口。"
            )
        elif not previous[0] or not previous[1]:
            self.logger.log("qq_recovered", pids=sorted(pids))
            self._report("[QQ] QQ 已恢复，辅助功能正常。")
        return None

    def _refresh_windows(self) -> list[GroupWindow]:
        """检测当前所有独立群窗口；窗口增删时同步日志与 UI。"""
        windows = self._window_detector.detect()
        self.windows = windows
        signature = tuple(
            (window.hwnd, window.group_name, window.minimized)
            for window in windows
        )
        if signature != self._window_signature:
            self._window_signature = signature
            groups = [
                {
                    "name": window.group_name,
                    "label": window.display_name,
                    "hwnd": f"0x{window.hwnd:x}",
                    "minimized": window.minimized,
                }
                for window in windows
            ]
            self.logger.log("group_windows", groups=groups)
            if windows:
                labels = "、".join(window.display_name for window in windows)
                self._report(f"检测到 {len(windows)} 个群窗口: {labels}")
            else:
                self._report(
                    "未检测到独立群窗口；请在 QQ 中把目标群拖出为独立聊天窗口。"
                )
        current = {window.hwnd for window in windows}
        self._health_checked &= current
        self._window_errors = {
            hwnd: reason
            for hwnd, reason in self._window_errors.items()
            if hwnd in current
        }
        self._last_summary_by_hwnd = {
            hwnd: value
            for hwnd, value in self._last_summary_by_hwnd.items()
            if hwnd in current
        }
        self._last_bottom_log_by_hwnd = {
            hwnd: value
            for hwnd, value in self._last_bottom_log_by_hwnd.items()
            if hwnd in current
        }
        for window in windows:
            if window.hwnd in self._health_checked:
                continue
            self._health_checked.add(window.hwnd)
            self._health(window)
        return windows

    def _log_window_error(self, window: GroupWindow, exc: PerceptionError) -> None:
        previous = self._window_errors.get(window.hwnd)
        self._window_errors[window.hwnd] = exc.reason
        if previous == exc.reason:
            return
        self.logger.log(
            "scan_failed",
            group_name=window.group_name,
            group_label=window.display_name,
            hwnd=f"0x{window.hwnd:x}",
            reason=exc.reason,
            message=str(exc),
        )
        self._report(
            f"[{window.display_name}] [scan_failed] {exc.reason}: {exc}"
        )

    def _after_grab(self, window: WindowInfo, was_minimized: bool) -> None:
        """领取后延迟归还原前台，并恢复窗口原本的最小化状态。

        延迟用截止时间表达，不在这里阻塞：扫描线程可以把这段时间用于下一轮扫描。
        """
        if self._restore_hwnd is not None:
            self._restore_not_before = time.monotonic() + _RESTORE_DELAY_S
        if was_minimized and not is_minimized(window.hwnd):
            minimize_window(window.hwnd)

    def _block_actions(self, candidate: Candidate) -> None:
        """领取结果不明确：只停止发动作，继续监测，不结束运行。"""
        if self.grab_runner is not None:
            # 降级期间不再发动作，把可能残留的结果弹窗关掉，避免遮住列表。
            self.grab_runner.flush_pending_close()
        reason = (
            self.grab_runner.last_block_reason
            if self.grab_runner is not None
            else None
        ) or "grab_unsafe"
        now = time.monotonic()
        self._actions_blocked = reason
        self._blocked_candidate = candidate
        self._block_next_probe = now + 1.0
        self._block_probe_deadline = now + 10.0
        self.logger.log(
            "run_degraded",
            reason=reason,
            message_key=candidate.message_key,
            group_name=candidate.group_name,
            note="已停止自动领取，继续监测；该候选卡片状态明确后自动恢复",
        )
        self._report(
            f"[降级] 本次领取结果不明确（{reason}），已停止发动作并继续监测；"
            "该红包状态明确后自动恢复。"
        )

    def _resolve_blocked(self, result: ScanResult) -> None:
        """用卡片状态解除降级；卡片状态是结构事实，不是猜测。"""
        if self._actions_blocked is None or self._blocked_candidate is None:
            return
        key = self._blocked_candidate.message_key
        for candidate in result.candidates:
            if candidate.message_key == key:
                self._resolve_blocked_state(candidate.state, candidate)
                return
        # 候选已经滚出“最近几行”窗口，直接按行回读一次；限频并限时。
        now = time.monotonic()
        if self.action is None or self.window is None:
            return
        if now < self._block_next_probe or now > self._block_probe_deadline:
            return
        self._block_next_probe = now + 2.0
        state = self.action.card_state(self.window, self._blocked_candidate)
        self._resolve_blocked_state(state, self._blocked_candidate)

    def _resolve_blocked_state(
        self, state: CardState | None, candidate: Candidate
    ) -> None:
        status = status_from_card_state(state)
        if status is None:
            return
        if self.grab_runner is not None:
            try:
                self.grab_runner.store.finish(
                    candidate.message_key,
                    status,
                    error="resolved_by_card_state",
                )
            except (sqlite3.Error, OSError) as exc:
                self.logger.log(
                    "store_failed",
                    stage="resolve_blocked",
                    message_key=candidate.message_key,
                    message=str(exc),
                )
        self.logger.log(
            "action_block_resolved",
            message_key=candidate.message_key,
            state=state.value,
            status=status.value,
            reason=self._actions_blocked,
            group_name=candidate.group_name,
        )
        self._report(
            f"[恢复] 该红包卡片状态为 {state.value}，继续自动领取。"
        )
        self._actions_blocked = None
        self._blocked_candidate = None

    def _process_candidates(
        self, window: WindowInfo, result: ScanResult
    ) -> int | None:
        """处理一个窗口的候选；返回非 None 表示运行器应立即退出。"""
        self.window = window
        self._resolve_blocked(result)
        for candidate in result.candidates:
            if self._actions_blocked is not None:
                # 已降级：保留监测，不再发动作。
                break
            if should_skip_self(
                candidate.sender,
                self.config.session.self_name,
                self.config.policy.skip_self,
            ):
                self._log_filtered_once(candidate, "self")
                continue
            if candidate.card_type not in self.config.policy.allowed_types:
                self._log_filtered_once(candidate, "type")
                continue
            if candidate.state != CardState.UNOPENED:
                self._log_filtered_once(candidate, candidate.state.value)
                continue
            event, record = self.registry.observe(candidate)
            if event:
                self._log_candidate(event, candidate, record)

            if self.grab_runner is not None:
                # 已尝试过的候选（含人工复核后的 unknown）不再入队，
                # 也绝不能消耗自动模式的频率额度。
                try:
                    already_attempted = self.grab_runner.store.has_attempt(
                        candidate.message_key
                    )
                except (sqlite3.Error, OSError) as exc:
                    self.logger.log(
                        "store_failed",
                        stage="has_attempt",
                        message_key=candidate.message_key,
                        message=str(exc),
                        group_name=candidate.group_name,
                    )
                    self._report(f"[暂停] 尝试记录读取失败: {exc}")
                    self._exit_reason = "audit_unavailable"
                    return 1
                if already_attempted:
                    if candidate.message_key not in self._attempt_skipped:
                        self._attempt_skipped.add(candidate.message_key)
                        attempt = self.grab_runner.store.get(candidate.message_key)
                        self.logger.log(
                            "candidate_already_attempted",
                            message_key=candidate.message_key,
                            status=attempt.status if attempt else None,
                            group_name=candidate.group_name,
                        )
                    continue

            if self.config.app.mode == "automatic":
                if self.grab_runner is None:
                    continue
                reason = self._auto_reason(candidate)
                if reason:
                    self._log_auto_blocked_once(candidate, reason)
                    continue
                assert self.action_budget is not None
                self.action_budget.record(datetime.now())
                self._capture_foreground(window)
                was_minimized = is_minimized(window.hwnd)
                if not self.grab_runner.grab(
                    window, candidate, force_focus=False
                ):
                    self._after_grab(window, was_minimized)
                    self._block_actions(candidate)
                    continue
                self._after_grab(window, was_minimized)
                continue

            if self.grab_runner is not None:
                if candidate.message_key in self._declined:
                    continue
                if not self._approve(candidate):
                    self._declined.add(candidate.message_key)
                    self.logger.log(
                        "candidate_declined",
                        message_key=candidate.message_key,
                        group_name=candidate.group_name,
                    )
                    continue
                self._declined.add(candidate.message_key)
                self._capture_foreground(window)
                was_minimized = is_minimized(window.hwnd)
                if not self.grab_runner.grab(window, candidate):
                    self._after_grab(window, was_minimized)
                    self._block_actions(candidate)
                    continue
                self._after_grab(window, was_minimized)
        return None

    def _count_scan(self) -> None:
        self._pending_scans += 1
        now = time.monotonic()
        if self._pending_scans >= 10 or now - self._last_scan_flush >= 5.0:
            self._flush_scans()

    def _flush_scans(self) -> None:
        count = self._pending_scans
        if count <= 0:
            return
        runner = self.grab_runner
        if runner is not None:
            try:
                runner.store.increment_scan(self.run_id, count)
            except Exception:
                pass
        self._pending_scans = 0
        self._last_scan_flush = time.monotonic()

    def _log_scan_summary(
        self,
        window: WindowInfo,
        result: ScanResult,
        debug: bool,
    ) -> None:
        now = time.monotonic()
        last = self._last_summary_by_hwnd.get(window.hwnd, 0.0)
        if not debug and now - last < 10.0:
            return
        self._last_summary_by_hwnd[window.hwnd] = now
        pruned = self.registry.prune(datetime.now())
        self._filtered_logged = {
            key: value
            for key, value in self._filtered_logged.items()
            if (datetime.now() - value[1]).total_seconds()
            <= self.config.policy.candidate_ttl_seconds
        }
        self._auto_blocked = {
            key: value
            for key, value in self._auto_blocked.items()
            if (datetime.now() - value[1]).total_seconds()
            <= self.config.policy.candidate_ttl_seconds
        }
        group_name = getattr(window, "group_name", None)
        self.logger.log(
            "scan_summary",
            group_name=group_name,
            group_label=getattr(window, "display_name", None),
            hwnd=f"0x{window.hwnd:x}",
            rows=result.rows,
            visible_rows=result.visible_rows,
            candidates=len(result.candidates),
            at_bottom=result.at_bottom,
            elapsed_ms=round(result.elapsed_ms, 2),
            registry_size=len(self.registry.records),
            pruned=pruned,
        )
        prefix = f"[{group_name}] " if group_name else ""
        self._report(
            f"{prefix}[扫描] rows={result.rows} visible={result.visible_rows} "
            f"candidates={len(result.candidates)} at_bottom={result.at_bottom} "
            f"elapsed={result.elapsed_ms:.1f}ms tracked={len(self.registry.records)}"
        )

    def _run_independent_windows(
        self,
        *,
        once: bool,
        duration_seconds: float | None,
        debug: bool,
    ) -> int:
        """顺序扫描所有独立群窗口；后台领取后归还前台并恢复最小化。"""
        self._report(
            "目标群：自动识别；请把需要监测的群在 QQ 中拖出为独立聊天窗口。"
        )
        windows = self._refresh_windows()
        if not windows:
            self.logger.log("run_failed", reason="group_windows_not_found")
            self._report(
                "启动失败: 未检测到独立群窗口。请先在 QQ 中把目标群拖出为"
                "独立聊天窗口，然后重试。"
            )
            return 2

        started = time.monotonic()
        next_window_refresh = started + _WINDOW_REFRESH_INTERVAL_S
        try:
            while not self._stop.is_set():
                self._checkpoint()
                if self._stop.is_set():
                    break
                if (
                    duration_seconds is not None
                    and time.monotonic() - started >= duration_seconds
                ):
                    break
                if self.config.app.mode == "automatic" and self.logger.failed:
                    self._report("[自动] 审计日志不可写，已停止自动动作。")
                    self._exit_reason = "log_unavailable"
                    return 1
                qq_issue = self._check_qq_status()
                if qq_issue:
                    self._stop.set()
                    self.logger.log("run_stopped", reason=qq_issue)
                    return 2
                if time.monotonic() < self._focus_hold_until:
                    # 刚把前台还给用户，短时间内不再抢占。
                    self._sleep(self.config.perception.poll_interval_ms / 1000)
                    continue

                now = time.monotonic()
                if now >= next_window_refresh:
                    # 窗口集合按固定间隔刷新；扫描循环不再每轮重识别全部窗口。
                    windows = self._refresh_windows()
                    next_window_refresh = now + _WINDOW_REFRESH_INTERVAL_S
                if not windows:
                    now = time.monotonic()
                    if now - self._last_no_window_log >= 10.0:
                        self._last_no_window_log = now
                        self.logger.log("group_windows_missing")
                        self._report(
                            "暂无群窗口；请在 QQ 中把目标群拖出为独立聊天窗口。"
                        )
                    if once:
                        self.logger.log(
                            "run_stopped", reason="group_windows_missing"
                        )
                        return 2
                    # 没有窗口时每轮都重新检测，用户拖出窗口后能尽快接上。
                    next_window_refresh = 0.0
                    self._sleep(max(0.5, self.config.perception.poll_interval_ms / 1000))
                    continue

                for window in windows:
                    self._checkpoint()
                    if self._stop.is_set():
                        break
                    self.window = window
                    try:
                        result = self.perception.scan(window)
                    except PerceptionError as exc:
                        self.perception.invalidate(window.hwnd)
                        self._window_detector.invalidate(window.hwnd)
                        self._health_checked.discard(window.hwnd)
                        # 窗口句柄可能已变化，下一轮立即重新识别。
                        next_window_refresh = 0.0
                        self._log_window_error(window, exc)
                        continue
                    self._count_scan()
                    self._window_errors.pop(window.hwnd, None)

                    if (
                        self.config.app.mode == "automatic"
                        and result.at_bottom is not True
                    ):
                        now = time.monotonic()
                        last = self._last_bottom_log_by_hwnd.get(window.hwnd, 0.0)
                        if now - last >= 10.0:
                            self._last_bottom_log_by_hwnd[window.hwnd] = now
                            self.logger.log(
                                "auto_blocked",
                                reason="not_at_bottom",
                                group_name=window.group_name,
                                at_bottom=result.at_bottom,
                            )
                            self._report(
                                f"[{window.display_name}] [自动] 消息列表不在底部，"
                                "跳过本轮；请保持窗口显示最新消息。"
                            )
                        continue

                    code = self._process_candidates(window, result)
                    if code is not None:
                        return code
                    self._log_scan_summary(window, result, debug)

                if once:
                    break
                self._sleep(self.config.perception.poll_interval_ms / 1000)
        except KeyboardInterrupt:
            self.logger.log("run_stopped", reason="keyboard_interrupt")
            self._report("\n已停止。")
            return 0
        finally:
            self._flush_scans()
            if self.grab_runner is not None:
                # 退出前把未确认关闭的结果弹窗处理掉，不把弹窗留给用户。
                self.grab_runner.flush_pending_close()
            self._restore_foreground(require_user_active=False, force=True)
            self.logger.log(
                "run_finished",
                reason=self._finish_reason(),
            )
        return 0

    def _capture_foreground(self, window: WindowInfo | None = None) -> None:
        target = window or self.window
        if not self.config.action.restore_foreground or target is None:
            return
        if self.config.session.window_mode == "independent_windows":
            # 独立群窗口模式全程不抢占前台，Invoke 在后台完成，无需记录与归还。
            return
        if is_foreground(target.hwnd):
            return
        previous = foreground_hwnd()
        if previous and previous != target.hwnd:
            if self._restore_hwnd != previous:
                self.logger.log(
                    "focus_captured",
                    hwnd=previous,
                    group_name=getattr(target, "group_name", None),
                )
            self._restore_hwnd = previous
            self._focus_captured_at = time.monotonic()
            self._restore_pending_logged = False
            self._restore_deadline = 0.0

    def _clear_restore(self) -> None:
        self._restore_hwnd = None
        self._focus_captured_at = None
        self._restore_pending_logged = False
        self._restore_deadline = 0.0
        self._restore_not_before = 0.0

    def _mark_restored(self, target: int) -> None:
        self._clear_restore()
        self._focus_hold_until = (
            time.monotonic() + self.config.action.focus_hold_seconds
        )
        self.logger.log("focus_restored", hwnd=target)
        self._report("[自动] 已归还原前台窗口。")

    def _restore_foreground(
        self, *, require_user_active: bool, force: bool = False
    ) -> None:
        if self._restore_hwnd is None or self.window is None:
            return
        if not force and time.monotonic() < self._restore_not_before:
            # 刚从领取动作回来，等弹窗与 QQ 激活稳定后再归还。
            return
        current = foreground_hwnd()
        if current == self._restore_hwnd:
            self._clear_restore()
            return
        if current != self.window.hwnd:
            # 领取动作可能把 QQ 的其他窗口带到前台；只有前台仍是 QQ 时才归还，
            # 避免用户已切到别的应用时被强行抢回。
            path = (process_path(current) or "").lower() if current else ""
            if not path.endswith("\\" + self.config.platform.process_name.lower()):
                self._clear_restore()
                return
        if self._restore_deadline and time.monotonic() > self._restore_deadline:
            self.logger.log("focus_restore_gave_up", hwnd=self._restore_hwnd)
            self._clear_restore()
            return
        input_age = last_input_age_ms()
        input_moment = time.monotonic() - input_age / 1000
        self_caused = abs(input_moment - self._self_input_at) < 0.4
        recent_input = input_age < self.config.action.respect_user_input_ms and not self_caused
        # 聚焦有 1.2s 稳定等待，用户可能在等待期间恢复操作；按输入时刻判断。
        interacted_since = (
            self._focus_captured_at is not None
            and input_moment >= self._focus_captured_at
            and not self_caused
        )
        if require_user_active and not recent_input and not interacted_since:
            return
        target = self._restore_hwnd
        if set_foreground(target):
            self._mark_restored(target)
            return
        # 前台锁：短暂模拟一次 1px 鼠标移动获取前台权限后重试；仅用于归还。
        nudge_mouse()
        time.sleep(0.05)
        if set_foreground(target):
            self._mark_restored(target)
            return
        if not self._restore_pending_logged:
            self._restore_pending_logged = True
            self._restore_deadline = time.monotonic() + 20
            self.logger.log("focus_restore_pending", hwnd=target)

    def _try_scroll_to_bottom(self, result: ScanResult) -> bool:
        if not self.config.action.scroll_to_bottom or self.action is None:
            return False
        if result.viewport is None or self.window is None:
            return False
        now = time.monotonic()
        if now - self._last_scroll_at < 2.0:
            return False
        if (
            self.config.perception.pause_on_user_active
            and last_input_age_ms() < self.config.action.respect_user_input_ms
        ):
            return False
        self._last_scroll_at = now
        self._self_input_at = now
        if self.config.session.window_mode == "main":
            self._capture_foreground()
            try:
                self.window = self.perception.ensure_focus(self.window, force=True)
            except PerceptionError:
                return False
        ok = self.action.scroll_to_bottom(result.viewport)
        self.logger.log("scroll_to_bottom", ok=ok, at_bottom=result.at_bottom)
        self._report("[自动] 列表不在底部，向下滚轮回到末尾。")
        if ok:
            time.sleep(0.6)
            if self.config.session.window_mode == "main":
                self._restore_foreground(require_user_active=False, force=True)
        return ok

    def run(
        self,
        *,
        once: bool = False,
        duration_seconds: float | None = None,
        debug: bool = False,
    ) -> int:
        self.logger.log(
            "run_started",
            mode=self.config.app.mode,
            config=self.config.model_dump(mode="json"),
        )
        self._report(
            f"运行: mode={self.config.app.mode} poll={self.config.perception.poll_interval_ms}ms "
            f"allowed_types={[item.value for item in self.config.policy.allowed_types]}"
        )
        self._report(f"日志: {self.logger.path}")
        if self.config.app.mode == "observe":
            self._report("本模式只读，不产生点击；按 Ctrl+C 停止。")
        elif self.config.app.mode == "assist":
            self._report("人工确认模式：只有输入 y 后才会产生一次领取动作；Ctrl+C 停止。")
        else:
            self._report("自动模式：仅允许类型且未领取的候选；受频率、冷却、静默时段和用户空闲约束。")

        if self.config.session.window_mode == "independent_windows":
            return self._run_independent_windows(
                once=once,
                duration_seconds=duration_seconds,
                debug=debug,
            )

        try:
            self._refresh_window()
        except PerceptionError as exc:
            self.logger.log("run_failed", reason=exc.reason, message=str(exc))
            self._report(f"启动失败: {exc.reason}: {exc}")
            return 2

        if self.config.session.window_mode == "main":
            assert self.window is not None
            previous = foreground_hwnd()
            if (
                self.config.action.restore_foreground
                and previous
                and previous != self.window.hwnd
            ):
                self._restore_hwnd = previous
            show_window(self.window.hwnd)
            time.sleep(0.4)
            try:
                self.window = self.perception.find_target()
            except PerceptionError:
                pass
            target_chat = self.config.session.target_chat or ""
            if self.action is not None:
                ready = self.action.ensure_chat(self.window, target_chat)
                self.logger.log("chat_selected", chat=target_chat, ok=ready)
                self._report(f"目标会话: {target_chat!r} {'已就绪' if ready else '切换失败'}")
                if not ready:
                    self._restore_foreground(require_user_active=False, force=True)
                    return 1
            else:
                current = self.perception.active_chat(self.window)
                if current != target_chat:
                    self.logger.log(
                        "chat_mismatch", expected=target_chat, actual=current
                    )
                    self._report(
                        f"当前会话为 {current!r}，不是目标 {target_chat!r}；"
                        "observe 不会自动切换，请手动切换后重启。"
                    )
                    self._restore_foreground(require_user_active=False, force=True)
                    return 1
            self._restore_foreground(require_user_active=False, force=True)

        if not self._health():
            if once:
                self.logger.log("run_stopped", reason="health_check_failed")
                return 2
            self._report("健康检查失败，持续观察仍会重试；如长时间失败请检查窗口/辅助功能参数。")

        started = time.monotonic()
        error_count = 0
        deferred_count = 0
        try:
            while not self._stop.is_set():
                self._checkpoint()
                if self._stop.is_set():
                    break
                if duration_seconds is not None and time.monotonic() - started >= duration_seconds:
                    break
                if self.config.app.mode == "automatic" and self.logger.failed:
                    self._report("[自动] 审计日志不可写，已停止自动动作。")
                    self._exit_reason = "log_unavailable"
                    return 1
                qq_issue = self._check_qq_status()
                if qq_issue:
                    self._stop.set()
                    self.logger.log("run_stopped", reason=qq_issue)
                    return 2
                if time.monotonic() < self._focus_hold_until:
                    # 刚把前台还给用户，短时间内不再抢占。
                    self._sleep(self.config.perception.poll_interval_ms / 1000)
                    continue
                if (
                    self.config.app.mode == "automatic"
                    and self.window is not None
                    and not is_foreground(self.window.hwnd)
                    and last_input_age_ms() < self.config.action.auto_focus_idle_ms
                ):
                    # 用户仍在操作，不抢前台；等真正空闲再扫描。
                    self._sleep(self.config.perception.poll_interval_ms / 1000)
                    continue
                assert self.window is not None
                try:
                    if self.config.session.window_mode != "main":
                        self._capture_foreground()
                    self.window = self.perception.ensure_focus(self.window)
                    result = self.perception.scan(self.window)
                    self._count_scan()
                    error_count = 0
                    deferred_count = 0
                    self._restore_foreground(require_user_active=True)
                except PerceptionError as exc:
                    error_count += 1
                    event = "scan_deferred" if exc.reason == "user_active" else "scan_failed"
                    self.logger.log(event, reason=exc.reason, message=str(exc), error_count=error_count)
                    self._report(f"[{event}] {exc.reason}: {exc}")
                    if exc.reason == "user_active":
                        deferred_count += 1
                        if once and deferred_count >= 5:
                            return 2
                        self._sleep(0.8)
                        continue
                    if exc.reason in {
                        "window_not_found",
                        "message_list_missing",
                        "ml_list_missing",
                        "no_message_rows",
                        "no_visible_rows",
                    }:
                        self.perception.invalidate()
                        try:
                            self._refresh_window()
                        except PerceptionError as refresh_exc:
                            self.logger.log(
                                "window_refresh_failed",
                                reason=refresh_exc.reason,
                                message=str(refresh_exc),
                            )
                    if once:
                        return 2
                    self._sleep(max(0.5, self.config.perception.poll_interval_ms / 1000))
                    continue

                if self.config.app.mode == "automatic" and result.at_bottom is not True:
                    if self._try_scroll_to_bottom(result):
                        continue
                    bottom_now = time.monotonic()
                    if bottom_now - self._last_bottom_log >= 10.0:
                        self._last_bottom_log = bottom_now
                        self.logger.log(
                            "auto_blocked",
                            reason="not_at_bottom",
                            at_bottom=result.at_bottom,
                        )
                        self._report("[自动] 消息列表不在底部，跳过本轮；不上滚历史。")
                    if once:
                        break
                    self._sleep(self.config.perception.poll_interval_ms / 1000)
                    continue

                assert self.window is not None
                code = self._process_candidates(self.window, result)
                if code is not None:
                    return code
                self._log_scan_summary(self.window, result, debug)

                if once:
                    break
                self._sleep(self.config.perception.poll_interval_ms / 1000)
        except KeyboardInterrupt:
            self.logger.log("run_stopped", reason="keyboard_interrupt")
            self._report("\n已停止。")
            return 0
        finally:
            self._flush_scans()
            if self.grab_runner is not None:
                # 退出前把未确认关闭的结果弹窗处理掉，不把弹窗留给用户。
                self.grab_runner.flush_pending_close()
            self._restore_foreground(require_user_active=False, force=True)
            self.logger.log(
                "run_finished",
                reason=self._finish_reason(),
            )

        return 0
