"""单次领取流程：聚焦、Invoke、回读结果、关闭弹窗与审计。"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from decimal import Decimal
from typing import Any, Callable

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
from qqred.domain.policy import status_from_card_state

# 本机实测：UIA 动作（Invoke / DoDefaultAction）稳定在 500ms 左右；超过该阈值
# 说明 QQ 渲染层变慢（历史事件 2,571ms），继续跑只会一直落后。
SLOW_INVOKE_MS = 1000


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
        # 最近一次返回 False 的原因码；协调器据此记录“降级”而不是猜。
        self.last_block_reason: str | None = None
        # 已发出关闭动作、尚未确认消失的弹窗；下一次动作前统一兜底。
        self._pending_close: tuple[WindowInfo, Any] | None = None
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

    def _block(self, reason: str) -> bool:
        """记录“本次不能继续发动作”的原因；调用方据此降级而不是结束运行。"""
        self.last_block_reason = reason
        return False

    def flush_pending_close(self) -> bool:
        """确认上一次的弹窗已关闭；仍存在就再关一次并等消失。

        返回 False 表示弹窗关不掉：此时不应再发动作，否则点击会落在遮罩上。
        """
        pending = self._pending_close
        if pending is None:
            return True
        self._pending_close = None
        window, popup = pending
        try:
            if self.action.find_popup(window, allow_full=False) is None:
                return True
        except Exception:
            pass
        try:
            closed = self.action.close(window, popup, wait=True)
        except Exception:
            closed = False
        if closed:
            self.logger.log("popup_close_flushed", confirmed=True)
            return True
        self.logger.log("popup_close_flushed", confirmed=False)
        return False

    def grab(
        self,
        window: WindowInfo,
        candidate: Candidate,
        *,
        force_focus: bool = True,
    ) -> bool:
        """执行一次领取；返回 False 表示结果不明确，应停止发动作。

        返回 False 不等于结束运行：协调器会保留监测，等卡片状态变明确后自动恢复。
        """
        self.last_block_reason = None
        if self.store.has_attempt(candidate.message_key):
            return True
        # 上一次的结果弹窗必须先确认关掉，否则本次点击会落在遮罩上。
        if not self.flush_pending_close():
            self.logger.log(
                "popup_close_flushed",
                confirmed=False,
                message_key=candidate.message_key,
            )
            self._report("[暂停] 上一个结果弹窗无法关闭，停止发动作。")
            return self._block("popup_stuck")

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
            return self._block("store_unavailable")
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
            return self._block("focus_failed")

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
            return self._block("audit_failed")
        if self.config.session.window_mode == "main":
            # 主窗口后台扫描时不占前台；Invoke 前先快速聚焦，避免 UIA 调用等待激活。
            focused = focus_window(window, 200)
            if focused is None:
                self._finish(candidate, GrabStatus.UNKNOWN, error="focus:main_window")
                self.logger.log("grab_failed", reason="focus:main_window")
                self._report("[领取失败] 主窗口聚焦失败")
                return self._block("focus_failed_main")
            window = focused

        invoke_started = time.monotonic()
        try:
            self.action.invoke(window, candidate)
        except ActionError as exc:
            self._finish(candidate, GrabStatus.UNKNOWN, error=exc.reason)
            self.logger.log("grab_failed", reason=exc.reason, message=str(exc))
            self._report(f"[领取失败] {exc.reason}: {exc}")
            return self._block(f"invoke:{exc.reason}")
        invoke_ms = int((time.monotonic() - invoke_started) * 1000)
        if invoke_ms >= SLOW_INVOKE_MS:
            # 单次点击明显超出本机基线：记下来并提示用户，而不是继续空转。
            self.logger.log(
                "renderer_slow",
                message_key=candidate.message_key,
                invoke_ms=invoke_ms,
                threshold_ms=SLOW_INVOKE_MS,
                **group_fields,
            )
            self._report(
                f"[警告] QQ 响应变慢（Invoke {invoke_ms}ms，正常约 500ms），"
                "建议重启 QQ 后继续。"
            )

        self.logger.log(
            "grab_invoked", message_key=candidate.message_key, invoke_ms=invoke_ms
        )
        popup_started = time.monotonic()
        popup = self.action.wait_result(
            window, self.config.action.dialog_timeout_ms
        )
        popup_ms = int((time.monotonic() - popup_started) * 1000)
        if popup is None:
            state = self.action.card_state(window, candidate)
            reason = (
                "result_timeout_but_opened"
                if state == CardState.OPENED
                else "result_timeout"
            )
            recovered = status_from_card_state(state)
            if recovered is not None and recovered != GrabStatus.ALREADY_TAKEN:
                # 没有弹窗，但卡片已经写明“已被领完/已过期”：结构事实，直接记账。
                self._finish(
                    candidate, recovered, error=f"card_state_{state.value}"
                )
                self.logger.log(
                    "grab_failed",
                    reason=reason,
                    card_state=state.value if state is not None else None,
                    final_status=recovered.value,
                )
                self._report(
                    f"[领取失败] {reason}，卡片状态 {state.value}，"
                    f"按 {recovered.value} 记录并继续。"
                )
                return True
            self._finish(candidate, GrabStatus.UNKNOWN, error=reason)
            self.logger.log(
                "grab_failed",
                reason=reason,
                card_state=state.value if state is not None else None,
            )
            self._report(f"[领取失败] {reason}")
            return self._block(reason)

        read_started = time.monotonic()
        result = self.action.read_result(
            popup, self.config.action.result_ready_timeout_ms
        )
        read_ms = int((time.monotonic() - read_started) * 1000)
        latency_ms = int((time.monotonic() - started) * 1000)

        if result.detail_view:
            # 自己发送的红包点开后是领取详情页，无法领取；关闭后继续运行，不暂停。
            # 该次尝试只用于去重与日志，统计页面不展示。
            close_started = time.monotonic()
            closed = self.action.close(window, popup, wait=False)
            close_ms = int((time.monotonic() - close_started) * 1000)
            finished = self._finish(
                candidate, GrabStatus.SELF_PACKET, error="self_packet_detail"
            )
            self.logger.log(
                "grab_detail_view",
                message_key=candidate.message_key,
                status=GrabStatus.SELF_PACKET.value,
                latency_ms=latency_ms,
                popup_class=result.popup_class,
                invoke_ms=invoke_ms,
                popup_ms=popup_ms,
                read_ms=read_ms,
                close_ms=close_ms,
                closed=closed,
                audit_failed=not finished,
                **group_fields,
            )
            if not finished:
                self._report(
                    "[暂停] 详情页已关闭，但尝试记录写入失败，请人工核对。"
                )
                return self._block("audit_failed")
            if not closed:
                self._report(
                    f"{group_prefix}[跳过] 自己发送的红包详情页关闭失败，已暂停发动作。"
                )
                return self._block("detail_close_failed")
            self._pending_close = (window, popup)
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
        safe_status = (
            GrabStatus.UNKNOWN
            if result.status in (GrabStatus.UNKNOWN, GrabStatus.NETWORK_ERROR)
            else result.status
        )
        # 弹窗文案读不懂时回读卡片状态：点击后的卡片 Name 是结构事实，
        # “已被领完/已领取/已过期”可以直接定性，不必升级为人工复核。
        resolved_state: CardState | None = None
        resolved_error: str | None = None
        if safe_status == GrabStatus.UNKNOWN:
            resolved_state = self.action.card_state(window, candidate)
            recovered = status_from_card_state(resolved_state)
            if recovered is not None:
                safe_status = recovered
                resolved_error = f"card_state_{resolved_state.value}"
        self.logger.log(
            "grab_result",
            message_key=candidate.message_key,
            status=result.status.value,
            final_status=safe_status.value,
            card_state=(
                resolved_state.value if resolved_state is not None else None
            ),
            amount=str(result.amount) if result.amount is not None else None,
            latency_ms=latency_ms,
            invoke_ms=invoke_ms,
            popup_ms=popup_ms,
            read_ms=read_ms,
            popup_class=result.popup_class,
            has_price=result.has_price,
            has_status=result.has_status,
            text_count=result.text_count,
            **group_fields,
            **text_fields,
        )
        self._report(
            f"{group_prefix}[结果] {safe_status.value} | amount={result.amount} | "
            f"text={result.raw_text!r} | {latency_ms}ms | "
            f"popup={result.popup_class} price={result.has_price} "
            f"status={result.has_status} texts={result.text_count} "
            f"invoke={invoke_ms}ms read={read_ms}ms"
        )

        close_started = time.monotonic()
        closed = self.action.close(window, popup, wait=False)
        close_ms = int((time.monotonic() - close_started) * 1000)
        if not closed:
            finished = self._finish(
                candidate,
                safe_status,
                amount=result.amount,
                error=resolved_error or "close_failed",
            )
            self.logger.log(
                "grab_close_failed",
                message_key=candidate.message_key,
                status=safe_status.value,
                amount=(
                    str(result.amount) if result.amount is not None else None
                ),
                close_ms=close_ms,
                **group_fields,
            )
            # 红包已经领取成功，只是结果弹窗未能确认关闭；仍然计入本次统计，
            # 但停止继续发动作，等待人工核对界面状态。
            self.logger.log(
                "grab_finished",
                message_key=candidate.message_key,
                status=safe_status.value,
                amount=(
                    str(result.amount) if result.amount is not None else None
                ),
                latency_ms=latency_ms,
                invoke_ms=invoke_ms,
                popup_ms=popup_ms,
                read_ms=read_ms,
                close_ms=close_ms,
                close_failed=True,
                audit_failed=not finished,
                **group_fields,
            )
            self._report(
                f"{group_prefix}[结果] 红包已领取，但结果弹窗关闭失败，停止发动作。"
            )
            return self._block("close_failed")

        # 关闭动作已发出但不等消失；下一次动作前由 flush_pending_close 兜底。
        self._pending_close = (window, popup)

        if not self._finish(
            candidate, safe_status, amount=result.amount, error=resolved_error
        ):
            self.logger.log(
                "grab_finished",
                message_key=candidate.message_key,
                status=safe_status.value,
                amount=None,
                latency_ms=latency_ms,
                audit_failed=True,
            )
            self._report("[暂停] 结果已读出但尝试记录写入失败，请人工核对。")
            return self._block("audit_failed")
        self.logger.log(
            "grab_finished",
            message_key=candidate.message_key,
            status=safe_status.value,
            amount=str(result.amount) if result.amount is not None else None,
            latency_ms=latency_ms,
            invoke_ms=invoke_ms,
            popup_ms=popup_ms,
            read_ms=read_ms,
            close_ms=close_ms,
            **group_fields,
        )
        self._report(
            f"{group_prefix}[完成] status={safe_status.value} latency={latency_ms}ms"
        )
        if safe_status == GrabStatus.UNKNOWN:
            return self._block("unknown_unresolved")
        return True
