"""WebUI 与 Python 后端之间的桥：配置、群列表、运行控制、事件轮询。"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError

from qqred import __version__
from qqred.adapters import windows_tasks
from qqred.adapters.attempt_store import AttemptStore
from qqred.adapters.jsonl_log import JsonlLogger
from qqred.adapters.qq_shortcut import update_launch_shortcut
from qqred.adapters.uia_windows import detect_group_windows
from qqred.app.qq import (
    environment_status as qq_environment_status,
    find_qq_path,
    launch_qq,
    restart_qq as restart_qq_process,
    terminate_qq,
)
from qqred.config import Config, save_config
from qqred.domain.models import Candidate
from qqred.domain.schedule import SchedulePlan
from qqred.webui.paths import resolve_data_dir, resolve_log_dir
from qqred.webui.scheduler import RunScheduler, window_payload
from qqred.webui.worker import RunnerThread


@dataclass
class ApprovalSlot:
    request_id: str
    candidate: Candidate
    result: bool = False
    done: threading.Event = field(default_factory=threading.Event)


@dataclass
class LogMigration:
    id: str
    old_dir: Path
    new_dir: Path
    cancel: threading.Event = field(default_factory=threading.Event)
    lock: threading.RLock = field(default_factory=threading.RLock)
    progress: int = 0
    state: str = "running"  # running / done / canceled / error
    message: str = ""


class _MigrationCanceled(Exception):
    pass


def _candidate_payload(candidate: Candidate) -> dict[str, Any]:
    return {
        "group_name": candidate.group_name,
        "card_type": candidate.card_type.value,
        "state": candidate.state.value,
        "title": candidate.title,
        "sender": candidate.sender,
        "bbox": list(candidate.bbox) if candidate.bbox else None,
    }


def _parse_github_repo(url: str) -> tuple[str, str] | None:
    """从仓库地址解析 owner/repo；只支持 github.com。"""
    text = (url or "").strip().rstrip("/")
    match = re.match(r"https?://github\.com/([^/]+)/([^/]+)", text)
    if not match:
        return None
    owner, repo = match.group(1), match.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    return owner, repo


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value or ""))


def _is_newer(latest: str, current: str) -> bool:
    """按数字段比较版本；1.1 与 1.1.0 视为相同。"""
    left = _version_tuple(latest)
    right = _version_tuple(current)
    size = max(len(left), len(right))
    left += (0,) * (size - len(left))
    right += (0,) * (size - len(right))
    return left > right


class DesktopApi:
    def __init__(
        self,
        config: Config,
        config_path: Path,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self.config = config
        self._on_quit = on_quit
        self._window: Any = None
        self._lock = threading.RLock()
        self._worker: RunnerThread | None = None
        self._pending: ApprovalSlot | None = None
        self._quitting = False
        self._line_seq = 0
        self._event_seq = 0
        self._lines: deque[dict[str, Any]] = deque(maxlen=2000)
        self._events: deque[dict[str, Any]] = deque(maxlen=500)
        self._stats_count = 0
        self._stats_amount = Decimal("0")
        self._scheduler: RunScheduler | None = None
        self._scheduler_logger: JsonlLogger | None = None
        self._scheduler_log_date = ""
        self._migration: LogMigration | None = None
        self._migration_guard = threading.Lock()
        self._task_registered: bool | None = None
        self._task_sync_lock = threading.Lock()
        self._state: dict[str, Any] = {
            "running": False,
            "mode": config.app.mode,
            "target": self._target(config),
            "scan": "",
            "scan_group": "",
            "success_count": 0,
            "amount": "0.00",
            "last_error": None,
            "notice": None,
            "pending_approval": None,
            "groups": [],
            "window_status": {},
            "run_id": None,
        }

    def _attach_window(self, window: Any) -> None:
        self._window = window

    def _state_snapshot(self) -> dict[str, Any]:
        state = copy.deepcopy(self._state)
        scheduler = self._scheduler
        if scheduler is not None:
            state["schedule"] = scheduler.snapshot()
        else:
            state["schedule"] = {
                "enabled": False,
                "state": "disabled",
                "active": False,
                "window": None,
                "next": None,
                "message": "调度线程未启动",
                "auto_started": False,
                "updated_at": None,
            }
        return state

    def config_snapshot(self) -> Config:
        with self._lock:
            return self.config.model_copy(deep=True)

    def runner_running(self) -> bool:
        with self._lock:
            worker = self._worker
            return bool(worker is not None and worker.is_alive())

    def scheduler_start_run(self, config: Config) -> dict[str, Any]:
        return self.start_run(config.model_dump(mode="json"))

    def scheduler_stop_run(self) -> None:
        self.stop_run()

    def scheduler_report(self, text: str) -> None:
        self._push_line(text)

    def scheduler_event(self, record: dict[str, Any]) -> None:
        self._push_event(record)

    def scheduler_log_event(self, event: str, **fields: Any) -> None:
        """把定时状态写入当天 events JSONL，便于事后排查。"""
        try:
            config = self.config_snapshot()
            log_dir = resolve_log_dir(config, self.config_path)
            today = datetime.now().strftime("%Y%m%d")
            if self._scheduler_logger is None or self._scheduler_log_date != today:
                self._scheduler_logger = JsonlLogger(
                    log_dir, "scheduler", config.session.id
                )
                self._scheduler_log_date = today
            self._scheduler_logger.log(event, **fields)
        except Exception:
            pass

    def start_scheduler(self) -> None:
        with self._lock:
            if self._scheduler is not None:
                return
            scheduler = RunScheduler(self)
            self._scheduler = scheduler
        scheduler.start()
        self._sync_task_in_background()
        if self.config_snapshot().schedule.enabled:
            self._push_line("[定时] 调度线程已启动，等待计划时间段。")

    def stop_scheduler(self) -> None:
        with self._lock:
            scheduler = self._scheduler
            self._scheduler = None
        if scheduler is None:
            return
        scheduler.stop()
        if scheduler.is_alive():
            scheduler.join(timeout=1.5)

    # ---------- JS API ----------
    def bootstrap(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "version": __version__,
                "config": self.config.model_dump(mode="json"),
                "state": self._state_snapshot(),
                "line_seq": self._line_seq,
                "event_seq": self._event_seq,
            }

    def poll(self, line_seq: int = 0, event_seq: int = 0) -> dict[str, Any]:
        try:
            line_after = int(line_seq)
            event_after = int(event_seq)
        except (TypeError, ValueError):
            line_after, event_after = 0, 0
        with self._lock:
            lines = [item for item in self._lines if item["seq"] > line_after]
            events = [item for item in self._events if item["seq"] > event_after]
            return {
                "ok": True,
                "line_seq": self._line_seq,
                "event_seq": self._event_seq,
                "lines": lines,
                "events": events,
                "state": self._state_snapshot(),
            }

    def stats(self, scope: str = "current") -> dict[str, Any]:
        """统计：scope=current 表示本次/最近一次运行，all 表示总计。"""
        if scope not in ("current", "all"):
            return {"ok": False, "error": "scope 只能是 current 或 all"}
        with self._lock:
            config = self.config.model_copy(deep=True)
            run_id = self._state.get("run_id")
        data_dir = resolve_data_dir(config, self.config_path)
        store: AttemptStore | None = None
        try:
            store = AttemptStore(data_dir / "attempts.sqlite3")
            if scope == "current" and not run_id:
                run_id = store.latest_run_id()
            selected_run = (
                store.get_run(run_id)
                if scope == "current" and run_id
                else None
            )
            data = store.stats(
                run_id=run_id if scope == "current" else None
            )
            return {
                "ok": True,
                "scope": scope,
                "run_id": run_id if scope == "current" else None,
                "run": selected_run,
                "summary": data["summary"],
                "groups": data["groups"],
                "runs": store.recent_runs(10),
            }
        except (OSError, sqlite3.Error) as exc:
            return {"ok": False, "error": f"读取统计失败: {exc}"}
        finally:
            if store is not None:
                store.close()

    def save_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            config = Config.model_validate(payload)
        except ValidationError as exc:
            return {"ok": False, "error": self._validation_text(exc)}
        with self._lock:
            previous = self.config
            changed = config != previous
        if changed:
            try:
                save_config(config, self.config_path)
            except OSError as exc:
                return {"ok": False, "error": f"保存配置失败: {exc}"}
        with self._lock:
            self.config = config
            self._state["mode"] = config.app.mode
            groups = self._state.get("groups") or []
            if config.session.window_mode == "independent_windows" and groups:
                self._state["target"] = "、".join(
                    item.get("label") or item.get("name") or ""
                    for item in groups
                )
            else:
                self._state["target"] = self._target(config)
        warnings = self._apply_side_effects(previous, config) if changed else []
        return {"ok": True, "warnings": warnings}

    def _apply_side_effects(self, previous: Config, config: Config) -> list[str]:
        warnings: list[str] = []
        if config.startup.enabled != previous.startup.enabled:
            result = windows_tasks.set_autostart(config.startup.enabled)
            if result.get("ok"):
                self._push_line(
                    "[启动] 已启用开机自启（HKCU Run）。"
                    if config.startup.enabled
                    else "[启动] 已关闭开机自启。"
                )
            else:
                warnings.append(result.get("error") or "开机自启设置失败")
        if config.schedule != previous.schedule:
            self._sync_task_in_background()
        if config.logging != previous.logging:
            self._scheduler_logger = None
        return warnings

    def _sync_task_in_background(self) -> None:
        if not windows_tasks.is_packaged():
            return
        threading.Thread(
            target=self._sync_task_worker, name="qqred-task-sync", daemon=True
        ).start()

    def _sync_task_worker(self) -> None:
        if not self._task_sync_lock.acquire(blocking=False):
            return
        try:
            windows_tasks.cleanup_legacy()
            config = self.config_snapshot()
            exists = windows_tasks.schedule_task_exists()
            self._task_registered = exists
            should_register = bool(
                config.schedule.enabled
                and config.schedule.run_when_closed
                and config.schedule.ranges
                and config.schedule.days
            )
            if should_register:
                result = windows_tasks.register_schedule_task(
                    config.schedule.days, config.schedule.ranges
                )
            elif exists:
                result = windows_tasks.remove_schedule_task()
            else:
                return
            if result.get("ok"):
                self._push_line(f"[定时] {result.get('message') or '任务计划已同步'}")
            else:
                message = result.get("error") or "任务计划同步失败"
                self._push_line(f"[定时] {message}")
                self._push_event({"event": "schedule_task_error", "message": message})
        except Exception as exc:
            self._push_line(f"[定时] 任务计划同步异常: {exc}")
        finally:
            self._task_sync_lock.release()

    def schedule_status(self, include_task: bool = False) -> dict[str, Any]:
        config = self.config_snapshot()
        schedule = config.schedule
        now = datetime.now()
        plan: SchedulePlan | None = None
        if schedule.ranges:
            try:
                plan = SchedulePlan(schedule.days, schedule.ranges)
            except ValueError:
                plan = None
        active = plan.active_window(now) if plan and schedule.enabled else None
        upcoming = plan.next_window(now) if plan and schedule.enabled else None
        scheduler = self._scheduler
        if scheduler is not None:
            runtime = scheduler.snapshot()
        else:
            runtime = {
                "enabled": schedule.enabled,
                "state": "disabled" if not schedule.enabled else "waiting",
                "active": bool(active),
                "window": window_payload(active),
                "next": window_payload(upcoming),
                "message": "定时未启用"
                if not schedule.enabled
                else "调度线程未启动（请重新打开程序）",
                "auto_started": False,
                "updated_at": now.isoformat(timespec="seconds"),
            }
        task: dict[str, Any] = {
            "name": windows_tasks.TASK_NAME,
            "registered": self._task_registered,
            "checked": False,
        }
        if include_task:
            registered = windows_tasks.schedule_task_exists()
            self._task_registered = registered
            task = {"name": windows_tasks.TASK_NAME, "registered": registered, "checked": True}
        return {
            "ok": True,
            "packaged": windows_tasks.is_packaged(),
            "scheduler": runtime,
            "plan": {
                "days": schedule.days,
                "ranges": schedule.ranges,
                "description": plan.describe() if plan else "未设置",
                "stop_manual": schedule.stop_manual,
                "run_when_closed": schedule.run_when_closed,
                "active": window_payload(active),
                "next": window_payload(upcoming),
            },
            "startup": {
                "enabled": config.startup.enabled,
                "launch_qq": config.startup.launch_qq,
                "registered": windows_tasks.autostart_enabled(),
            },
            "task": task,
        }

    def sync_schedule_task(self, action: str) -> dict[str, Any]:
        if action == "register":
            config = self.config_snapshot()
            result = windows_tasks.register_schedule_task(
                config.schedule.days, config.schedule.ranges
            )
        elif action == "remove":
            result = windows_tasks.remove_schedule_task()
        else:
            return {"ok": False, "error": "action 只能是 register 或 remove"}
        if result.get("ok"):
            self._task_registered = action == "register"
        self._push_line(
            f"[定时] {result.get('message') or result.get('error') or action}"
        )
        return result

    def detect_windows(self) -> dict[str, Any]:
        """检测用户拖出的独立群窗口；只读，不产生输入。"""
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return {
                    "ok": False,
                    "error": "运行中会持续自动检测群窗口，请查看运行日志或先停止。",
                }
            config = self.config.model_copy(deep=True)
        try:
            groups = detect_group_windows(
                config.platform.process_name, config.platform.window_class
            )
        except Exception as exc:
            return {"ok": False, "error": f"检测群窗口失败: {exc}"}
        payload = [
            {
                "name": group.group_name,
                "label": group.display_name,
                "hwnd": f"0x{group.hwnd:x}",
                "minimized": group.minimized,
            }
            for group in groups
        ]
        with self._lock:
            self._state["groups"] = payload
            current = {item["hwnd"] for item in payload}
            self._state["window_status"] = {
                hwnd: status
                for hwnd, status in self._state.get("window_status", {}).items()
                if hwnd in current
            }
            if payload:
                self._state["target"] = "、".join(
                    item["label"] for item in payload
                )
            elif self.config.session.window_mode == "independent_windows":
                self._state["target"] = "未检测到群窗口"
        return {"ok": True, "groups": payload}

    def environment_status(self) -> dict[str, Any]:
        status = qq_environment_status(self.config.platform.qq_path)
        return {
            "ok": True,
            "qq_path": status["path"],
            "qq_running": status["running"],
            "qq_accessibility": status["accessibility"],
            "qq_pids": status["pids"],
            "webview2": True,
        }

    def complete_onboarding(self) -> dict[str, Any]:
        with self._lock:
            config = self.config.model_copy(deep=True)
            config.app.onboarded = True
            if config != self.config:
                try:
                    save_config(config, self.config_path)
                except OSError as exc:
                    return {"ok": False, "error": f"保存配置失败: {exc}"}
                self.config = config
            return {
                "ok": True,
                "config": self.config.model_dump(mode="json"),
            }

    def save_qq_path(self, path: str) -> dict[str, Any]:
        raw = (path or "").strip()
        if raw:
            candidate = Path(raw).expanduser()
            if not candidate.is_file():
                return {"ok": False, "error": "指定的 QQ 程序不存在，请选择 QQ.exe。"}
            raw = str(candidate)
        with self._lock:
            config = self.config.model_copy(deep=True)
            config.platform.qq_path = raw
            if config != self.config:
                try:
                    save_config(config, self.config_path)
                except OSError as exc:
                    return {"ok": False, "error": f"保存配置失败: {exc}"}
                self.config = config
        return {"ok": True}

    def restart_qq(self) -> dict[str, Any]:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return {"ok": False, "error": "运行中不能重启 QQ，请先停止。"}
        path = find_qq_path(self.config.platform.qq_path)
        if not path:
            return {
                "ok": False,
                "code": "qq_not_found",
                "error": "未找到 QQ 程序，请在设置中配置 QQ.exe 路径。",
            }
        ok = restart_qq_process(path)
        if not ok:
            return {"ok": False, "error": "QQ 重启失败，请手动启动后重试。"}
        return {"ok": True, "message": "QQ 已带辅助功能参数重启。"}

    def set_qq_launch_shortcut(self, enabled: bool = True) -> dict[str, Any]:
        """创建或删除桌面上的“QQ（收成者）”快捷方式。"""
        path = ""
        if enabled:
            path = find_qq_path(self.config.platform.qq_path)
            if not path:
                return {
                    "ok": False,
                    "error": "未找到 QQ 程序，请先在设置中配置 QQ.exe 路径。",
                }
        return update_launch_shortcut(path, bool(enabled))

    def start_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._quitting:
            return {"ok": False, "error": "程序正在退出，无法启动。"}
        try:
            config = Config.model_validate(payload)
        except ValidationError as exc:
            return {"ok": False, "error": self._validation_text(exc)}
        if config.app.mode == "automatic" and not config.policy.allow_automatic:
            return {
                "ok": False,
                "error": "自动模式需要先勾选“允许自动领取（automatic 总开关）”。",
            }

        qq_status = qq_environment_status(config.platform.qq_path)
        if not qq_status["running"]:
            qq_path = qq_status["path"]
            if not qq_path:
                return {
                    "ok": False,
                    "code": "qq_not_found",
                    "error": "未找到 QQ 程序，请先在设置中配置 QQ.exe 路径。",
                }
            if not launch_qq(qq_path):
                return {"ok": False, "error": "QQ 启动失败，请检查路径或手动启动。"}
            return {
                "ok": False,
                "code": "qq_launching",
                "error": "QQ 正在带辅助功能参数启动，请稍候重试。",
            }
        if not qq_status["accessibility"]:
            return {
                "ok": False,
                "code": "qq_restart_required",
                "error": "QQ 正在运行但未带 --force-renderer-accessibility，需要重启 QQ。",
            }

        if config.session.window_mode == "independent_windows":
            try:
                groups = detect_group_windows(
                    config.platform.process_name, config.platform.window_class
                )
            except Exception as exc:
                return {
                    "ok": False,
                    "code": "group_windows_error",
                    "error": f"检测群窗口失败: {exc}",
                }
            if not groups:
                return {
                    "ok": False,
                    "code": "group_windows_not_found",
                    "error": (
                        "未检测到群聊天独立窗口。请先在 QQ 中把目标群拖出为"
                        "独立聊天窗口，再点击开始。"
                    ),
                }

        if config != self.config:
            try:
                save_config(config, self.config_path)
            except OSError as exc:
                return {"ok": False, "error": f"保存配置失败: {exc}"}

        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return {"ok": False, "error": "已有运行中的实例。"}
            self.config = config
            self._stats_count = 0
            self._stats_amount = Decimal("0")
            self._state.update(
                running=True,
                mode=config.app.mode,
                target=self._target(config),
                scan="",
                scan_group="",
                success_count=0,
                amount="0.00",
                last_error=None,
                notice=None,
                pending_approval=None,
                groups=[],
                run_id=None,
            )
            worker = RunnerThread(
                config,
                self.config_path,
                on_line=self._push_line,
                on_event=self._push_event,
                approver=self._request_approval,
            )
            self._worker = worker
            worker.start()
        return {"ok": True}

    def _start_saved(self) -> dict[str, Any]:
        return self.start_run(self.config.model_dump(mode="json"))

    def stop_run(self) -> dict[str, Any]:
        with self._lock:
            worker = self._worker
            pending = self._pending
        if pending is not None:
            pending.result = False
            pending.done.set()
        if worker is not None:
            worker.stop()
        return {"ok": True}

    def resolve_approval(self, request_id: str, allowed: bool) -> dict[str, Any]:
        with self._lock:
            pending = self._pending
            if pending is None or pending.request_id != request_id:
                return {"ok": False, "error": "该确认请求已失效。"}
            pending.result = bool(allowed)
            pending.done.set()
        return {"ok": True}

    def open_data_dir(self) -> dict[str, Any]:
        with self._lock:
            config = self.config
        data_dir = resolve_data_dir(config, self.config_path)
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            os.startfile(str(data_dir))  # noqa: S606 - Windows 桌面应用
        except OSError as exc:
            return {"ok": False, "error": f"无法打开数据目录: {exc}"}
        return {"ok": True}

    def paths_status(self) -> dict[str, Any]:
        config = self.config_snapshot()
        data_dir = resolve_data_dir(config, self.config_path)
        log_dir = resolve_log_dir(config, self.config_path)
        writable = False
        error = ""
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            writable = os.access(log_dir, os.W_OK)
            if not writable:
                error = "目录不可写，请更换位置或检查权限。"
        except OSError as exc:
            error = f"目录不可用: {exc}"
        return {
            "ok": True,
            "config_path": str(self.config_path),
            "data_dir": str(data_dir),
            "log_dir": str(log_dir),
            "log_dir_custom": bool((config.logging.dir or "").strip()),
            "log_writable": writable,
            "log_error": error,
            "repo_url": config.ui.repo_url,
        }

    def choose_qq_file(self) -> dict[str, Any]:
        """打开文件选择器选取 QQ.exe，并立即保存到配置。"""
        window = self._window
        if window is None:
            return {"ok": False, "error": "窗口尚未就绪，无法打开文件选择器。"}
        try:
            import webview

            dialog = getattr(webview, "FileDialog", None)
            open_dialog = dialog.OPEN if dialog is not None else webview.OPEN_DIALOG
            selected = window.create_file_dialog(
                open_dialog,
                allow_multiple=False,
                file_types=("QQ 程序 (*.exe)",),
            )
        except Exception as exc:
            return {"ok": False, "error": f"打开文件选择器失败: {exc}"}
        if not selected:
            return {"ok": False, "cancelled": True, "error": "已取消选择。"}
        path = selected[0] if isinstance(selected, (list, tuple)) else selected
        result = self.save_qq_path(str(path))
        if not result.get("ok"):
            return result
        return {"ok": True, "path": str(path)}

    def choose_log_dir(self) -> dict[str, Any]:
        window = self._window
        if window is None:
            return {"ok": False, "error": "窗口尚未就绪，无法打开目录选择器。"}
        try:
            import webview

            dialog = getattr(webview, "FileDialog", None)
            folder = dialog.FOLDER if dialog is not None else webview.FOLDER_DIALOG
            selected = window.create_file_dialog(folder)
        except Exception as exc:
            return {"ok": False, "error": f"打开目录选择器失败: {exc}"}
        if not selected:
            return {"ok": False, "cancelled": True, "error": "已取消选择。"}
        return {"ok": True, "log_dir": str(selected[0])}

    # ---------- 日志目录迁移 ----------

    def migrate_log_dir(self, new_dir: str) -> dict[str, Any]:
        raw = (new_dir or "").strip()
        if not raw:
            return {"ok": False, "error": "日志目录不能为空。"}
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.config_path.parent / path
        path = path.resolve()
        config = self.config_snapshot()
        old_dir = resolve_log_dir(config, self.config_path)
        if path == old_dir:
            return {
                "ok": True,
                "migration_id": "",
                "progress": 100,
                "no_change": True,
                "message": "日志目录未改变。",
            }
        with self._migration_guard:
            current = self._migration
            if current is not None and current.state == "running":
                return {"ok": False, "error": "已有日志迁移正在进行。"}
            migration = LogMigration(
                id=uuid.uuid4().hex[:10],
                old_dir=old_dir,
                new_dir=path,
            )
            self._migration = migration
        threading.Thread(
            target=self._run_log_migration,
            args=(migration,),
            name="qqred-log-migration",
            daemon=True,
        ).start()
        return {
            "ok": True,
            "migration_id": migration.id,
            "new_dir": str(path),
        }

    def migration_status(self, migration_id: str) -> dict[str, Any]:
        with self._migration_guard:
            migration = self._migration
        if migration is None or migration.id != migration_id:
            return {"ok": False, "error": "迁移任务不存在或已结束。"}
        with migration.lock:
            return {
                "ok": True,
                "id": migration.id,
                "progress": migration.progress,
                "state": migration.state,
                "message": migration.message,
                "new_dir": str(migration.new_dir),
            }

    def cancel_log_migration(self, migration_id: str) -> dict[str, Any]:
        with self._migration_guard:
            migration = self._migration
        if migration is None or migration.id != migration_id:
            return {"ok": False, "error": "迁移任务不存在或已结束。"}
        migration.cancel.set()
        return {"ok": True}

    def _set_migration(
        self,
        migration: LogMigration,
        progress: int | None = None,
        state: str | None = None,
        message: str | None = None,
    ) -> None:
        with migration.lock:
            if progress is not None:
                migration.progress = max(0, min(100, int(progress)))
            if state is not None:
                migration.state = state
            if message is not None:
                migration.message = message

    @staticmethod
    def _migration_log_files(directory: Path) -> list[Path]:
        if not directory.is_dir():
            return []
        allowed = {".jsonl", ".log", ".txt"}
        return sorted(
            item
            for item in directory.iterdir()
            if item.is_file() and item.suffix.lower() in allowed
        )

    def _run_log_migration(self, migration: LogMigration) -> None:
        worker = self._worker
        running = bool(worker is not None and worker.is_alive())
        paused = False
        staging: Path | None = None
        try:
            self._set_migration(
                migration, 2, "running", "正在准备迁移日志目录…"
            )
            if running and worker is not None:
                worker.pause()
                if not worker.wait_paused(10.0):
                    worker.resume()
                    raise RuntimeError("当前任务未能在 10 秒内暂停，请稍后重试。")
                paused = True
            if migration.cancel.is_set():
                raise _MigrationCanceled

            self._set_migration(migration, 5, "running", "正在迁移日志文件…")
            new_dir = migration.new_dir
            new_dir.mkdir(parents=True, exist_ok=True)
            probe = new_dir / f".hb-write-{migration.id}"
            probe.write_text("", encoding="utf-8")
            probe.unlink()

            files = self._migration_log_files(migration.old_dir)
            staging = new_dir / f".hb-migration-{migration.id}"
            staging.mkdir(parents=True, exist_ok=True)
            total = max(1, len(files))
            for index, source in enumerate(files):
                if migration.cancel.is_set():
                    raise _MigrationCanceled
                shutil.copy2(source, staging / source.name)
                self._set_migration(
                    migration,
                    6 + int(74 * (index + 1) / total),
                    "running",
                    "正在迁移日志文件…",
                )
                time.sleep(0.06)
            if not files:
                time.sleep(0.35)
                self._set_migration(migration, 80, "running", "正在更新日志目录…")
            if migration.cancel.is_set():
                raise _MigrationCanceled

            for staged in sorted(staging.iterdir()):
                target = new_dir / staged.name
                if target.exists():
                    if target.suffix.lower() == ".jsonl":
                        with staged.open("rb") as source, target.open("ab") as sink:
                            shutil.copyfileobj(source, sink)
                        staged.unlink()
                    else:
                        shutil.move(
                            str(staged),
                            str(
                                new_dir
                                / f"{staged.stem}.migrated-{migration.id}{staged.suffix}"
                            ),
                        )
                else:
                    shutil.move(str(staged), str(target))
            shutil.rmtree(staging, ignore_errors=True)
            staging = None

            if migration.cancel.is_set():
                raise _MigrationCanceled
            self._set_migration(migration, 90, "running", "正在应用新日志目录…")
            config = self.config_snapshot()
            config.logging.dir = str(new_dir)
            result = self.save_config(config.model_dump(mode="json"))
            if not result.get("ok"):
                raise RuntimeError(result.get("error") or "保存配置失败。")
            if running and worker is not None and worker.is_alive():
                worker.update_log_dir(new_dir)
            # 迁移成功后移除旧目录中的日志副本，保持真正的“迁移”语义。
            for source in files:
                try:
                    source.unlink()
                except OSError:
                    pass
            if paused and worker is not None:
                worker.resume()
                paused = False
            self._set_migration(migration, 100, "done", "日志目录迁移完成。")
            self._push_line(f"[日志] 日志目录已迁移到 {new_dir}")
        except _MigrationCanceled:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
            if paused and worker is not None:
                worker.resume()
            self._set_migration(migration, 0, "canceled", "已取消日志目录迁移。")
            self._push_line("[日志] 已取消日志目录迁移，日志目录未修改。")
        except Exception as exc:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
            if paused and worker is not None:
                worker.resume()
            self._set_migration(migration, 0, "error", str(exc))
            self._push_line(f"[日志] 日志目录迁移失败：{exc}")

    def open_log_dir(self) -> dict[str, Any]:
        config = self.config_snapshot()
        log_dir = resolve_log_dir(config, self.config_path)
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            os.startfile(str(log_dir))  # noqa: S606 - Windows 桌面应用
        except OSError as exc:
            return {"ok": False, "error": f"无法打开日志目录: {exc}"}
        return {"ok": True, "log_dir": str(log_dir)}

    def open_url(self, url: str) -> dict[str, Any]:
        target = (url or "").strip()
        if not target.startswith(("http://", "https://")):
            return {"ok": False, "error": "只允许打开 http/https 链接。"}
        try:
            webbrowser.open(target)
        except Exception as exc:
            return {"ok": False, "error": f"无法打开链接: {exc}"}
        return {"ok": True}

    def check_update(self) -> dict[str, Any]:
        """查询 GitHub 最新 Release，与当前版本比较。"""
        with self._lock:
            repo_url = self.config.ui.repo_url
        repo = _parse_github_repo(repo_url)
        if repo is None:
            return {"ok": False, "error": "仓库地址不是 GitHub 仓库，无法检查更新。"}
        owner, name = repo
        request = urllib.request.Request(
            f"https://api.github.com/repos/{owner}/{name}/releases/latest",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"Harvest/{__version__}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=6) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return {"ok": False, "error": f"检查失败：HTTP {exc.code}"}
        except (urllib.error.URLError, OSError) as exc:
            return {"ok": False, "error": f"检查失败：{exc}"}
        except json.JSONDecodeError:
            return {"ok": False, "error": "检查失败：返回内容无法解析。"}
        if not isinstance(payload, dict):
            return {"ok": False, "error": "检查失败：返回内容格式不正确。"}
        tag = str(payload.get("tag_name") or "").strip()
        if not tag:
            return {"ok": False, "error": "检查失败：发布信息缺少版本号。"}
        latest = tag.lstrip("vV")
        return {
            "ok": True,
            "current": __version__,
            "latest": latest,
            "has_update": _is_newer(latest, __version__),
            "name": payload.get("name") or tag,
            "url": payload.get("html_url") or repo_url,
            "published_at": payload.get("published_at"),
        }

    def hide_to_tray(self) -> dict[str, Any]:
        window = self._window
        if window is None:
            return {"ok": False, "error": "窗口尚未就绪。"}
        try:
            window.hide()
        except Exception as exc:
            return {"ok": False, "error": f"最小化到托盘失败: {exc}"}
        return {"ok": True}

    def quit_app(self, close_qq: bool = False) -> dict[str, Any]:
        self._quitting = True

        def _shutdown() -> None:
            # 留出时间让 JS API 的返回值送达前端，避免窗口在桥接调用完成前被销毁。
            time.sleep(0.18)
            if close_qq:
                try:
                    terminate_qq()
                except Exception:
                    pass
            if self._on_quit is not None:
                try:
                    self._on_quit()
                except Exception:
                    pass

        threading.Thread(target=_shutdown, daemon=True).start()
        return {"ok": True, "close_qq": bool(close_qq)}

    # ---------- 内部 ----------

    def _request_approval(self, candidate: Candidate) -> bool:
        if self._quitting:
            return False
        slot = ApprovalSlot(request_id=uuid.uuid4().hex, candidate=candidate)
        payload = _candidate_payload(candidate)
        with self._lock:
            self._pending = slot
            self._state["pending_approval"] = {"id": slot.request_id, "candidate": payload}
        self._push_event(
            {
                "event": "approval_required",
                "request_id": slot.request_id,
                "candidate": payload,
            }
        )
        while not slot.done.wait(0.2):
            if self._quitting:
                break
        with self._lock:
            if self._pending is slot:
                self._pending = None
            self._state["pending_approval"] = None
        return bool(slot.result)

    def _shutdown(self) -> None:
        self._quitting = True
        self.stop_scheduler()
        with self._lock:
            pending = self._pending
            worker = self._worker
        if pending is not None:
            pending.result = False
            pending.done.set()
        if worker is not None:
            worker.stop()
            worker.join(timeout=5)

    def _push_line(self, text: str) -> None:
        with self._lock:
            self._line_seq += 1
            self._lines.append({"seq": self._line_seq, "text": str(text)[:4000]})

    def _push_event(self, record: dict[str, Any]) -> None:
        with self._lock:
            self._event_seq += 1
            self._events.append({"seq": self._event_seq, "record": record})
            self._apply_event(record)

    def _apply_event(self, record: dict[str, Any]) -> None:
        event = record.get("event")
        if event == "run_started":
            self._state["running"] = True
            self._state["mode"] = record.get("mode") or self._state["mode"]
            self._state["run_id"] = record.get("run_id") or self._state.get("run_id")
        elif event == "chat_selected":
            if record.get("ok"):
                self._state["target"] = record.get("chat") or self._state["target"]
        elif event == "group_windows":
            groups = record.get("groups") or []
            self._state["groups"] = groups
            current = {item.get("hwnd") for item in groups}
            self._state["window_status"] = {
                hwnd: status
                for hwnd, status in self._state.get("window_status", {}).items()
                if hwnd in current
            }
            labels = [item.get("label") or item.get("name") for item in groups]
            self._state["target"] = (
                "、".join(label for label in labels if label)
                if labels
                else "未检测到群窗口"
            )
        elif event == "scan_summary":
            group_name = record.get("group_name")
            hwnd = record.get("hwnd")
            if hwnd:
                self._state.setdefault("window_status", {})[hwnd] = {
                    "group_name": group_name,
                    "group_label": record.get("group_label"),
                    "rows": record.get("rows"),
                    "visible_rows": record.get("visible_rows"),
                    "candidates": record.get("candidates"),
                    "at_bottom": record.get("at_bottom"),
                    "elapsed_ms": record.get("elapsed_ms"),
                    "ts": record.get("ts"),
                    "error": None,
                }
            prefix = f"{group_name} · " if group_name else ""
            self._state["scan_group"] = group_name or ""
            self._state["scan"] = (
                f"{prefix}{record.get('rows')} 行 / 可见 "
                f"{record.get('visible_rows')} / 候选 {record.get('candidates')} / "
                f"{record.get('elapsed_ms')}ms"
            )
        elif event == "scan_failed":
            hwnd = record.get("hwnd")
            if record.get("group_name"):
                self._state["scan_group"] = record.get("group_name")
            if hwnd:
                status = self._state.setdefault("window_status", {}).setdefault(
                    hwnd, {}
                )
                status.update(
                    {
                        "group_name": record.get("group_name"),
                        "group_label": record.get("group_label"),
                        "error": record.get("reason") or record.get("message"),
                        "ts": record.get("ts"),
                    }
                )
        elif event == "grab_finished" and record.get("status") == "success":
            self._stats_count += 1
            raw = record.get("amount")
            if raw is not None:
                try:
                    self._stats_amount += Decimal(str(raw))
                except (InvalidOperation, ValueError):
                    pass
            self._state["success_count"] = self._stats_count
            self._state["amount"] = f"{self._stats_amount:.2f}"
            self._state["notice"] = None
        elif event == "renderer_slow":
            self._state["notice"] = (
                f"QQ 响应变慢（Invoke {record.get('invoke_ms')}ms，正常约 500ms），"
                "建议重启 QQ"
            )
        elif event == "run_degraded":
            self._state["last_error"] = (
                f"已停止自动领取（{record.get('reason')}），仍在监测；"
                "该红包状态明确后自动恢复"
            )
        elif event == "action_block_resolved":
            self._state["last_error"] = None
        elif event in ("run_finished", "runner_exit"):
            self._state["running"] = False
            self._state["pending_approval"] = None
        elif event == "qq_missing":
            self._state["last_error"] = "QQ 已退出，运行已停止"
        elif event == "qq_accessibility_lost":
            self._state["last_error"] = "QQ 缺少辅助功能参数，运行已停止"
        elif event == "schedule_blocked":
            self._state["last_error"] = record.get("message") or "定时启动失败"
        elif event == "schedule_started":
            self._state["last_error"] = None
        elif event == "run_failed":
            self._state["last_error"] = record.get("reason") or record.get("message")
            self._state["running"] = False
        elif event == "approval_required":
            self._state["pending_approval"] = {
                "id": record.get("request_id"),
                "candidate": record.get("candidate"),
            }

    @staticmethod
    def _target(config: Config) -> str:
        if config.session.window_mode == "independent_windows":
            return "自动检测"
        return (config.session.target_chat or config.session.window_title or "").strip()

    @staticmethod
    def _validation_text(exc: ValidationError) -> str:
        parts = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error["loc"])
            parts.append(f"{location}: {error['msg']}")
        return "\n".join(parts)
