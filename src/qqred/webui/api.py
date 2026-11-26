"""WebUI 与 Python 后端之间的桥：配置、群列表、运行控制、事件轮询。"""

from __future__ import annotations

import copy
import os
import sqlite3
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError

from qqred import __version__
from qqred.adapters.attempt_store import AttemptStore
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
from qqred.webui.paths import resolve_data_dir
from qqred.webui.worker import RunnerThread


@dataclass
class ApprovalSlot:
    request_id: str
    candidate: Candidate
    result: bool = False
    done: threading.Event = field(default_factory=threading.Event)


def _candidate_payload(candidate: Candidate) -> dict[str, Any]:
    return {
        "group_name": candidate.group_name,
        "card_type": candidate.card_type.value,
        "state": candidate.state.value,
        "title": candidate.title,
        "sender": candidate.sender,
        "bbox": list(candidate.bbox) if candidate.bbox else None,
    }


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
        self._state: dict[str, Any] = {
            "running": False,
            "mode": config.app.mode,
            "target": self._target(config),
            "scan": "",
            "success_count": 0,
            "amount": "0.00",
            "last_error": None,
            "pending_approval": None,
            "groups": [],
            "window_status": {},
            "run_id": None,
        }

    def _attach_window(self, window: Any) -> None:
        self._window = window

    # ---------- JS API ----------
    def bootstrap(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "version": __version__,
                "config": self.config.model_dump(mode="json"),
                "state": copy.deepcopy(self._state),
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
                "state": copy.deepcopy(self._state),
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
        if config != self.config:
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
        return {"ok": True}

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

    def start_run(self, payload: dict[str, Any]) -> dict[str, Any]:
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
                success_count=0,
                amount="0.00",
                last_error=None,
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
            if close_qq:
                try:
                    terminate_qq()
                except Exception:
                    pass
            if self._on_quit is not None:
                self._on_quit()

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
            self._state["scan"] = (
                f"{prefix}{record.get('rows')} 行 / 可见 "
                f"{record.get('visible_rows')} / 候选 {record.get('candidates')} / "
                f"{record.get('elapsed_ms')}ms"
            )
        elif event == "scan_failed":
            hwnd = record.get("hwnd")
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
        elif event in ("run_finished", "runner_exit"):
            self._state["running"] = False
            self._state["pending_approval"] = None
        elif event == "qq_missing":
            self._state["last_error"] = "QQ 已退出，运行已停止"
        elif event == "qq_accessibility_lost":
            self._state["last_error"] = "QQ 缺少辅助功能参数，运行已停止"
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
