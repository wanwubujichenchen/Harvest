"""CLI 入口：观察、人工确认与自动领取。"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import uuid
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from qqred import __version__
from qqred.adapters.attempt_store import AttemptStore
from qqred.adapters.jsonl_log import JsonlLogger
from qqred.adapters.single_instance import AlreadyRunning, acquire
from qqred.adapters.uia_action import UiaAction
from qqred.adapters.uia_cache import UiaElementCache
from qqred.adapters.uia_perception import UiaPerception
from qqred.adapters.window import set_dpi_awareness
from qqred.app.coordinator import ObserveRunner
from qqred.app.grab import GrabRunner
from qqred.config import load_config
from qqred.domain.models import GrabStatus, PerceptionError


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Harvest：观察 / 人工确认 / 自动领取")
    parser.add_argument("--config", default="config.yaml", help="配置文件路径")
    parser.add_argument(
        "--mode",
        choices=["observe", "assist", "automatic"],
        default=None,
        help="覆盖配置中的运行模式",
    )
    parser.add_argument("--approve", action="append", default=[], help="批准指定 message_key，可重复")
    parser.add_argument("--non-interactive", action="store_true", help="未批准的候选直接跳过，不等待终端输入")
    parser.add_argument("--once", action="store_true", help="只扫描一次后退出")
    parser.add_argument("--duration", type=float, default=None, help="运行时长（秒），默认直到 Ctrl+C")
    parser.add_argument("--debug", action="store_true", help="每次扫描都输出摘要")
    parser.add_argument("--check", action="store_true", help="只做窗口与辅助功能健康检查后退出")
    parser.add_argument("--version", action="version", version=f"Harvest {__version__}")
    return parser.parse_args()


def _configure_stdio() -> None:
    """把标准输出改为 UTF-8，避免非中文控制台输出中文时报编码错误。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main() -> int:
    _configure_stdio()
    args = parse_args()
    try:
        config = load_config(Path(args.config))
    except FileNotFoundError as exc:
        print(f"配置错误: {exc}")
        return 2
    except ValidationError as exc:
        print("配置校验失败:")
        print(exc)
        return 2

    if args.mode:
        config.app.mode = args.mode
    if config.app.mode not in ("observe", "assist", "automatic"):
        print(f"不支持的运行模式: {config.app.mode}")
        return 2
    if config.app.mode == "automatic" and not config.policy.allow_automatic:
        print("automatic 未获配置允许：请显式设置 policy.allow_automatic: true。")
        return 2

    set_dpi_awareness()
    try:
        acquire(f"MoneyCliker-{config.session.id}")
    except AlreadyRunning:
        print("已有同会话实例在运行；请先停止另一个 Harvest 进程。")
        return 2
    except OSError as exc:
        print(f"单实例检查失败: {exc}")
        return 2

    if args.check:
        perception = UiaPerception(config)
        if config.session.window_mode == "independent_windows":
            groups = perception.detect_group_windows()
            if not groups:
                print("健康检查失败: 未检测到独立群窗口")
                return 2
            failed = False
            for group in groups:
                report = perception.health_check(group)
                if report.ok:
                    print(
                        f"[{group.display_name}] 健康检查通过: "
                        f"rows={report.rows} visible={report.visible_rows}"
                    )
                else:
                    failed = True
                    print(
                        f"[{group.display_name}] 健康检查未通过: "
                        f"reason={report.reason} rows={report.rows}"
                    )
            return 2 if failed else 0
        try:
            window = perception.find_target()
        except PerceptionError as exc:
            print(f"健康检查失败: {exc.reason}: {exc}")
            return 2
        report = perception.health_check(window)
        if report.ok:
            print(f"健康检查通过: rows={report.rows} visible={report.visible_rows}")
            return 0
        print(f"健康检查未通过: reason={report.reason} rows={report.rows}")
        return 2

    run_id = uuid.uuid4().hex[:12]
    try:
        logger = JsonlLogger(Path(config.app.data_dir), run_id, config.session.id)
    except OSError as exc:
        print(f"日志目录不可写: {exc}")
        return 2
    element_cache = UiaElementCache()
    perception = UiaPerception(config, element_cache)

    try:
        store = AttemptStore(Path(config.app.data_dir) / "attempts.sqlite3")
    except (OSError, sqlite3.Error) as exc:
        print(f"尝试/运行记录不可用: {exc}")
        return 2

    run_recorded = False
    run_status = "failed"
    try:
        recovered = store.mark_pending_unknown()
        if recovered:
            logger.log("attempt_recovered", count=recovered)
            print(f"已将 {recovered} 条未完成的尝试标记为 unknown，不自动重试。")
        if config.app.mode == "automatic":
            unknown = store.count_status(GrabStatus.UNKNOWN)
            if unknown:
                print(f"存在 {unknown} 条未复核的 unknown 尝试，拒绝启动 automatic。")
                return 2

        store.start_run(run_id, config.app.mode)
        run_recorded = True
        action: UiaAction | None = None
        grab_runner: GrabRunner | None = None
        if config.app.mode in ("assist", "automatic"):
            action = UiaAction(config, element_cache)
            grab_runner = GrabRunner(
                config,
                perception,
                action,
                store,
                logger,
                run_id=run_id,
                account=(
                    config.session.self_name or config.session.account_scope
                ),
            )

        runner = ObserveRunner(
            config,
            perception,
            logger,
            run_id,
            grab_runner=grab_runner,
            approved_keys=set(args.approve),
            non_interactive=args.non_interactive,
            action=action,
        )
        code = runner.run(
            once=args.once, duration_seconds=args.duration, debug=args.debug
        )
        run_status = "success" if code == 0 else "failed"
        return code
    except KeyboardInterrupt:
        run_status = "stopped"
        raise
    finally:
        if run_recorded:
            try:
                store.finish_run(run_id, run_status)
            except (sqlite3.Error, OSError) as exc:
                print(f"运行记录收尾失败: {exc}")
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
