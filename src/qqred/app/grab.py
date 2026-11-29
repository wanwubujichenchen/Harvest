"""单次领取流程：聚焦、Invoke、回读结果、关闭弹窗与审计。"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from decimal import Decimal
from typing import Callable

from qqred.adapters.attempt_store import AttemptStore
from qqred.adapters.jsonl_log import JsonlLogger
from qqred.adapters.uia_action import UiaAction
from qqred.adapters.uia_perception import UiaPerception
from qqred.adapters.window import WindowInfo, focus_window
from qqred.config import Config
from qqred.domain.models import (
    ActionError,
    Candidate,
    CardState,
    GrabStatus,
    PerceptionError,
)


class GrabRunner:
    def __init__(
        self,
        config: Config,
        perception: UiaPerception,
        action: UiaAction,
        store: AttemptStore,
        logger: JsonlLogger,
        reporter: Callable[[str], None] | None = None,
        *,
        run_id: str = "",
        account: str | None = None,
    ) -> None:
        self.config = config
        self.perception = perception
        self.action = action
        self.store = store
        self.logger = logger
        self._report = reporter or print
        self.run_id = run_id
        self.account = (
            account
            or config.session.self_name
            or config.session.account_scope
        )

    def _finish(
        self,
        candidate: Candidate,
        status: GrabStatus,
        *,
        amount: Decimal | None = None,
        error: str | None = None,
    ) -> bool:
        try:
            self.store.finish(candidate.message_key, status, amount=amount, error=error)
            return True
        except (sqlite3.Error, OSError) as exc:
            self.logger.log(
                "store_failed",
                message_key=candidate.message_key,
                stage="finish",
                message=str(exc),
            )
            self._report(f"[审计失败] 尝试记录写入失败: {exc}")
            return False

    def grab(
        self,
        window: WindowInfo,
        candidate: Candidate,
        *,
        force_focus: bool = True,
    ) -> bool:
        """执行一次领取；返回 False 表示需要暂停人工核对。"""
        if self.store.has_attempt(candidate.message_key):
            return True

        started = time.monotonic()
        try:
            self.store.start(
                candidate.message_key,
                candidate.message_row_id,
                run_id=self.run_id or None,
                group_name=candidate.group_name,
                account=self.account,
            )
        except (sqlite3.Error, OSError) as exc:
            self.logger.log(
                "store_failed",
                message_key=candidate.message_key,
                stage="start",
                message=str(exc),
            )
            self._report(f"[暂停] 尝试记录不可写，未发出任何输入: {exc}")
            return False
        group_fields = (
            {"group_name": candidate.group_name} if candidate.group_name else {}
        )
        self.logger.log(
            "grab_started",
            message_key=candidate.message_key,
            message_row_id=candidate.message_row_id,
            card_type=candidate.card_type.value,
            state=candidate.state.value,
            **group_fields,
        )
        group_prefix = f"[{candidate.group_name}] " if candidate.group_name else ""
        self._report(
            f"{group_prefix}[领取] {candidate.card_type.value} | "
            f"{candidate.title or '<无标题>'} | sender={candidate.sender!r} "
            f"rect={candidate.bbox}"
        )

        try:
            window = self.perception.ensure_focus(window, force=force_focus)
        except PerceptionError as exc:
            self._finish(candidate, GrabStatus.UNKNOWN, error=f"focus:{exc.reason}")
            self.logger.log("grab_failed", reason=f"focus:{exc.reason}", message=str(exc))
            self._report(f"[领取失败] 聚焦失败: {exc.reason}")
            return False

        try:
            self.store.mark_input_issued(candidate.message_key)
        except (sqlite3.Error, OSError) as exc:
            self.logger.log(
                "store_failed",
                message_key=candidate.message_key,
                stage="mark_input_issued",
                message=str(exc),
            )
            self._finish(
                candidate,
                GrabStatus.UNKNOWN,
                error="audit_failed_before_input",
            )
            self._report(f"[暂停] 无法登记输入状态，未发出任何输入: {exc}")
            return False
        if self.config.session.window_mode == "main":
            # 主窗口后台扫描时不占前台；Invoke 前先快速聚焦，避免 UIA 调用等待激活。
            focused = focus_window(window, 200)
            if focused is None:
                self._finish(candidate, GrabStatus.UNKNOWN, error="focus:main_window")
                self.logger.log("grab_failed", reason="focus:main_window")
                self._report("[领取失败] 主窗口聚焦失败")
                return False
            window = focused

        try:
            self.action.invoke(window, candidate)
        except ActionError as exc:
            self._finish(candidate, GrabStatus.UNKNOWN, error=exc.reason)
            self.logger.log("grab_failed", reason=exc.reason, message=str(exc))
            self._report(f"[领取失败] {exc.reason}: {exc}")
            return False

        self.logger.log("grab_invoked", message_key=candidate.message_key)
        popup = self.action.wait_result(
            window, self.config.action.dialog_timeout_ms
        )
        if popup is None:
            state = self.action.card_state(window, candidate)
            reason = (
                "result_timeout_but_opened"
                if state == CardState.OPENED
                else "result_timeout"
            )
            self._finish(candidate, GrabStatus.UNKNOWN, error=reason)
            self.logger.log("grab_failed", reason=reason)
            self._report(f"[领取失败] {reason}")
            return False

        result = self.action.read_result(
            popup, self.config.action.result_timeout_ms
        )
        latency_ms = int((time.monotonic() - started) * 1000)

        if result.detail_view:
            # 自己发送的红包点开后是领取详情页，无法领取；关闭后继续运行，不暂停。
            # 该次尝试只用于去重与日志，统计页面不展示。
            closed = self.action.close(window, popup)
            finished = self._finish(
                candidate, GrabStatus.SELF_PACKET, error="self_packet_detail"
            )
            self.logger.log(
                "grab_detail_view",
                message_key=candidate.message_key,
                status=GrabStatus.SELF_PACKET.value,
                latency_ms=latency_ms,
                popup_class=result.popup_class,
                closed=closed,
                audit_failed=not finished,
                **group_fields,
            )
            if not finished:
                self._report(
                    "[暂停] 详情页已关闭，但尝试记录写入失败，请人工核对。"
                )
                return False
            if not closed:
                self._report(
                    f"{group_prefix}[跳过] 自己发送的红包详情页关闭失败，已暂停。"
                )
                return False
            self._report(
                f"{group_prefix}[跳过] 打开的是自己发送的红包详情，已关闭并继续。"
            )
            return True

        status_text = result.raw_text
        if self.config.privacy.store_message_text:
            text_fields = {"status_text": status_text}
        else:
            text_fields = {
                "status_text_len": len(status_text) if status_text else 0,
                "status_text_hash": (
                    hashlib.sha256(status_text.encode("utf-8")).hexdigest()[:12]
                    if status_text
                    else None
                ),
            }
        self.logger.log(
            "grab_result",
            message_key=candidate.message_key,
            status=result.status.value,
            amount=str(result.amount) if result.amount is not None else None,
            latency_ms=latency_ms,
            popup_class=result.popup_class,
            has_price=result.has_price,
            has_status=result.has_status,
            text_count=result.text_count,
            **group_fields,
            **text_fields,
        )
        self._report(
            f"{group_prefix}[结果] {result.status.value} | amount={result.amount} | "
            f"text={result.raw_text!r} | {latency_ms}ms | "
            f"popup={result.popup_class} price={result.has_price} "
            f"status={result.has_status} texts={result.text_count}"
        )

        safe_status = (
            GrabStatus.UNKNOWN
            if result.status in (GrabStatus.UNKNOWN, GrabStatus.NETWORK_ERROR)
            else result.status
        )
        closed = self.action.close(window, popup)
        if not closed:
            finished = self._finish(
                candidate,
                safe_status,
                amount=result.amount,
                error="close_failed",
            )
            self.logger.log(
                "grab_close_failed",
                message_key=candidate.message_key,
                status=safe_status.value,
                amount=(
                    str(result.amount) if result.amount is not None else None
                ),
                **group_fields,
            )
            # 红包已经领取成功，只是结果弹窗未能确认关闭；仍然计入本次统计，
            # 但运行器会暂停等待人工核对界面状态。
            self.logger.log(
                "grab_finished",
                message_key=candidate.message_key,
                status=safe_status.value,
                amount=(
                    str(result.amount) if result.amount is not None else None
                ),
                latency_ms=latency_ms,
                close_failed=True,
                audit_failed=not finished,
                **group_fields,
            )
            self._report(
                f"{group_prefix}[结果] 红包已领取，但结果弹窗关闭失败，暂停。"
            )
            return False

        if not self._finish(candidate, safe_status, amount=result.amount):
            self.logger.log(
                "grab_finished",
                message_key=candidate.message_key,
                status=safe_status.value,
                amount=None,
                latency_ms=latency_ms,
                audit_failed=True,
            )
            self._report("[暂停] 结果已读出但尝试记录写入失败，请人工核对。")
            return False
        self.logger.log(
            "grab_finished",
            message_key=candidate.message_key,
            status=safe_status.value,
            amount=str(result.amount) if result.amount is not None else None,
            latency_ms=latency_ms,
            **group_fields,
        )
        self._report(
            f"{group_prefix}[完成] status={safe_status.value} latency={latency_ms}ms"
        )
        return safe_status != GrabStatus.UNKNOWN
