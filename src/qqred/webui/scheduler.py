"""托盘内定时调度：按配置的时间段自动开始/停止运行。"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

from qqred.domain.schedule import SchedulePlan, ScheduleWindow


def window_payload(window: ScheduleWindow | None) -> dict[str, Any] | None:
    if window is None:
        return None
    return {
        "range": window.label,
        "start": window.start.isoformat(timespec="minutes"),
        "end": window.end.isoformat(timespec="minutes"),
    }


class RunScheduler(threading.Thread):
    """只做三件事：到点开始、出区间停止、失败后有限重试。

    手动启动的运行不会被调度器停止；QQ 中断等运行期错误也不会在
    同一时间段内被自动重启，需等下一个时间段或用户手动开始。
    """

    INTERVAL_SECONDS = 2.0

    def __init__(self, api: Any) -> None:
        super().__init__(name="qqred-scheduler", daemon=True)
        self.api = api
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._snapshot: dict[str, Any] = {
            "enabled": False,
            "state": "disabled",
            "active": False,
            "window": None,
            "next": None,
            "message": "定时运行未启用",
            "auto_started": False,
            "updated_at": None,
        }
        self._window_key: str | None = None
        self._attempted = False
        self._auto_started = False
        self._manual_seen = False
        self._last_attempt = 0.0
        self._retry_delay = 30.0
        self._last_notice: str | None = None
        self._window_active = False
        # next_run 模式下冻结当前已生效的计划，窗口结束后再采用新配置。
        self._committed_plan: SchedulePlan | None = None

    # ---------- 生命周期 ----------
    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        try:
            import comtypes

            comtypes.CoInitialize()
        except Exception:
            pass
        try:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception as exc:  # 调度器自身不能把应用带崩
                    self._log_event("schedule_error", message=str(exc))
                    self.api.scheduler_report(f"[定时] 调度异常: {exc}")
                self._stop.wait(self.INTERVAL_SECONDS)
        finally:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._snapshot)

    # ---------- 调度 ----------
    def _log_event(self, event: str, **fields: Any) -> None:
        writer = getattr(self.api, "scheduler_log_event", None)
        if writer is None:
            return
        try:
            writer(event, **fields)
        except Exception:
            pass

    def tick(self, now: datetime | None = None) -> dict[str, Any]:
        moment = now or datetime.now()
        config = self.api.config_snapshot()
        schedule = config.schedule
        fresh_plan: SchedulePlan | None = None
        if schedule.ranges:
            try:
                fresh_plan = SchedulePlan(schedule.days, schedule.ranges)
            except ValueError:
                fresh_plan = None

        mode = getattr(config.ui, "config_apply_mode", "immediate")
        plan = fresh_plan
        if mode == "next_run" and schedule.enabled and self._committed_plan is not None:
            # 当前已生效的计划仍有窗口时，先沿用旧计划；窗口结束后再采用新配置。
            if self._committed_plan.active_window(moment) is not None:
                plan = self._committed_plan
        self._committed_plan = plan

        active = plan.active_window(moment) if plan else None
        upcoming = plan.next_window(moment) if plan else None
        running = bool(self.api.runner_running())

        if not schedule.enabled or plan is None or plan.empty:
            # 计划未启用或没有有效区间时，只收尾调度器自己启动的运行；
            # 手动启动的运行不应被空计划打断。
            should_stop = running and self._auto_started and mode == "immediate"
            if should_stop:
                self.api.scheduler_stop_run()
                self._log_event("schedule_disabled_stop", reason="no_active_plan")
                self.api.scheduler_report("[定时] 当前计划不再生效，已停止运行。")
                self._auto_started = False
            elif self._auto_started and not running:
                self._auto_started = False
            self._window_key = None
            self._attempted = False
            self._manual_seen = False
            self._last_notice = None
            self._window_active = False
            reason = (
                "定时计划未启用"
                if not schedule.enabled
                else "未配置有效的时间段（周一至周日至少一天 + 至少一个区间）"
            )
            return self._publish(moment, "disabled", False, None, upcoming, reason)

        if active is None:
            if self._auto_started and not running:
                self._auto_started = False
            # 仅当上一轮仍在时间段内时才按“时间段结束”处理；
            # 在时间段之外手动启动的运行不应被立即停掉。
            should_stop = running and (
                (schedule.stop_manual and self._window_active)
                or (mode == "immediate" and self._auto_started)
            )
            if should_stop:
                self.api.scheduler_stop_run()
                previous_window = self.snapshot().get("window") or {}
                self._log_event(
                    "schedule_window_stopped",
                    range=previous_window.get("range"),
                    start=previous_window.get("start"),
                    end=previous_window.get("end"),
                    reason="window_ended",
                )
                self.api.scheduler_report(
                    f"[定时] 时间段结束，已停止仍在运行的运行；下次："
                    f"{_next_text(upcoming)}"
                )
                self._auto_started = False
            self._window_key = None
            self._attempted = False
            self._manual_seen = False
            self._last_notice = None
            self._window_active = False
            return self._publish(
                moment,
                "waiting",
                False,
                None,
                upcoming,
                f"等待下一个时间段：{_next_text(upcoming)}"
                if upcoming
                else "没有可用的后续时间段",
            )

        key = active.start.isoformat()
        if key != self._window_key:
            self._window_key = key
            self._attempted = False
            self._manual_seen = False
            self._last_attempt = 0.0
            self._last_notice = None
            self._log_event(
                "schedule_window_entered",
                range=active.label,
                start=active.start.isoformat(timespec="seconds"),
                end=active.end.isoformat(timespec="seconds"),
            )
            self.api.scheduler_report(
                f"[定时] 进入时间段 {active.label}"
                f"（{active.start:%m-%d %H:%M} → {active.end:%m-%d %H:%M}）"
            )

        self._window_active = True
        if running:
            if self._auto_started:
                return self._publish(
                    moment, "running", True, active, upcoming, "计划内的运行中"
                )
            self._manual_seen = True
            return self._publish(
                moment,
                "manual",
                True,
                active,
                upcoming,
                "已有手动启动的运行；本时间段不再重复启动",
            )

        if self._manual_seen:
            return self._publish(
                moment,
                "finished",
                True,
                active,
                upcoming,
                "本时间段检测到手动运行，计划不再介入",
            )

        if self._attempted:
            return self._publish(
                moment,
                "finished",
                True,
                active,
                upcoming,
                "本时间段的计划运行已结束；下个时间段再启动",
            )

        if moment.timestamp() - self._last_attempt < self._retry_delay:
            return self._publish(
                moment, "retry", True, active, upcoming, self._last_notice or "等待重试"
            )

        self._last_attempt = moment.timestamp()
        try:
            result = self.api.scheduler_start_run(config)
        except Exception as exc:
            result = {"ok": False, "error": f"调度启动异常: {exc}"}

        if result.get("ok"):
            self._auto_started = True
            self._attempted = True
            self._retry_delay = 30.0
            self._last_notice = None
            message = f"已按计划开始（{active.label}）"
            self._log_event("schedule_run_started", range=active.label)
            self.api.scheduler_report(f"[定时] {message}")
            self.api.scheduler_event({"event": "schedule_started", "message": message})
            return self._publish(moment, "running", True, active, upcoming, message)

        code = result.get("code")
        message = result.get("error") or "启动失败"
        if code == "qq_launching":
            self._retry_delay = 8.0
            state = "retry"
            message = "QQ 正在启动，稍后自动重试"
        elif code == "qq_restart_required":
            self._retry_delay = 60.0
            state = "blocked"
            message = "QQ 未带辅助功能参数；请手动重启 QQ，定时会自动重试"
        else:
            self._retry_delay = 30.0
            state = "blocked"
        if message != self._last_notice:
            self._last_notice = message
            self._log_event(
                "schedule_start_failed", code=code, message=message
            )
            self.api.scheduler_report(f"[定时] 启动失败: {message}")
            self.api.scheduler_event(
                {"event": "schedule_blocked", "message": message, "code": code}
            )
        return self._publish(moment, state, True, active, upcoming, message)

    def _publish(
        self,
        now: datetime,
        state: str,
        active: bool,
        window: ScheduleWindow | None,
        upcoming: ScheduleWindow | None,
        message: str,
    ) -> dict[str, Any]:
        payload = {
            "enabled": state != "disabled",
            "state": state,
            "active": active,
            "window": window_payload(window),
            "next": window_payload(upcoming),
            "message": message,
            "auto_started": self._auto_started,
            "updated_at": now.isoformat(timespec="seconds"),
        }
        with self._lock:
            self._snapshot = payload
        return payload


def _next_text(window: ScheduleWindow | None) -> str:
    if window is None:
        return "无"
    return f"{window.start:%m-%d %H:%M}（{window.label}）"
