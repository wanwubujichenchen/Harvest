#!/usr/bin/env python3
"""M0 UIA 取证工具。

只读枚举 QQ 的顶层窗口和 UIA 树，输出本地 JSONL 与摘要，不产生任何鼠标键盘输入。

典型用法：
    python src/qqred/diagnostics/dump_uia.py
    python src/qqred/diagnostics/dump_uia.py --title-contains 测试群 --once
    python src/qqred/diagnostics/dump_uia.py --pid 1234 --once

交互模式：选定窗口后，每按一次回车重新 dump 一份带时间戳的文件；输入 q 退出。
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import sys
import time
from collections import Counter
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any

import uiautomation as auto

# 需要在样本里重点关注的词，用于快速定位红包卡片、按钮和结果文本。
KEYWORDS = (
    "红包", "领取", "已领", "领完", "过期", "专属", "口令", "接龙", "画图",
    "开", "继续", "查看", "已存入", "余额", "钱包", "发的",
)

PATTERN_IDS = {
    "Invoke": auto.PatternId.InvokePattern,
    "Value": auto.PatternId.ValuePattern,
    "SelectionItem": auto.PatternId.SelectionItemPattern,
    "Toggle": auto.PatternId.TogglePattern,
    "ExpandCollapse": auto.PatternId.ExpandCollapsePattern,
    "Scroll": auto.PatternId.ScrollPattern,
    "Text": auto.PatternId.TextPattern,
    "LegacyIAccessible": auto.PatternId.LegacyIAccessiblePattern,
    "Window": auto.PatternId.WindowPattern,
    "ItemContainer": auto.PatternId.ItemContainerPattern,
    "VirtualizedItem": auto.PatternId.VirtualizedItemPattern,
}


def set_dpi_awareness() -> None:
    """在调用 UIA 前固定 DPI 感知，避免坐标被系统虚拟化。"""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        pass


def process_path(pid: int) -> str | None:
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return None
    finally:
        kernel32.CloseHandle(handle)


def rect_tuple(control: auto.Control) -> tuple[int, int, int, int] | None:
    try:
        r = control.BoundingRectangle
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        return None


def supported_patterns(control: auto.Control) -> list[str]:
    found: list[str] = []
    for name, pattern_id in PATTERN_IDS.items():
        try:
            if control.GetPattern(pattern_id) is not None:
                found.append(name)
        except Exception:
            continue
    return found


def redact_text(text: str | None) -> str | None:
    if not text:
        return text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return f"<redacted len={len(text)} sha256={digest}>"


def window_rows(args: argparse.Namespace) -> list[auto.Control]:
    root = auto.GetRootControl()
    rows: list[auto.Control] = []
    for control in root.GetChildren():
        try:
            class_name = control.ClassName or ""
            if args.class_contains and args.class_contains not in class_name:
                continue
            if args.pid and control.ProcessId not in args.pid:
                continue
            if args.title_contains and args.title_contains not in (control.Name or ""):
                continue
            if args.process_name:
                path = process_path(control.ProcessId) or ""
                if not path.lower().endswith("\\" + args.process_name.lower()):
                    continue
            rows.append(control)
        except Exception:
            continue
    return rows


def print_windows(windows: list[auto.Control], args: argparse.Namespace) -> None:
    print(f"匹配到 {len(windows)} 个顶层窗口：")
    for index, window in enumerate(windows):
        rect = rect_tuple(window)
        path = process_path(window.ProcessId)
        print(
            f"  [{index}] pid={window.ProcessId} hwnd={int(window.NativeWindowHandle):#x} "
            f"class={window.ClassName!r} title={window.Name!r} rect={rect} "
            f"offscreen={window.IsOffscreen} process={path!r}"
        )


def select_window(windows: list[auto.Control], args: argparse.Namespace) -> auto.Control | None:
    if args.hwnd:
        for window in windows:
            try:
                if int(window.NativeWindowHandle) == args.hwnd:
                    return window
            except Exception:
                continue
        try:
            return auto.ControlFromHandle(args.hwnd)
        except Exception:
            return None

    if not windows:
        return None
    if len(windows) == 1:
        return windows[0]

    print_windows(windows, args)
    while True:
        try:
            raw = input("选择窗口编号（回车取消）: ").strip()
        except EOFError:
            return None
        if not raw:
            return None
        try:
            index = int(raw)
        except ValueError:
            print("请输入数字编号。")
            continue
        if 0 <= index < len(windows):
            return windows[index]
        print("编号超出范围。")


def collect_node(
    control: auto.Control,
    depth: int,
    path: str,
    include_patterns: bool,
    include_values: bool,
    redact: bool,
) -> dict[str, Any]:
    name = control.Name or ""
    class_name = control.ClassName or ""
    automation_id = control.AutomationId or ""
    item: dict[str, Any] = {
        "depth": depth,
        "path": path,
        "control_type": control.ControlTypeName,
        "class_name": class_name,
        "name": redact_text(name) if redact else name,
        "automation_id": automation_id,
        "rect": rect_tuple(control),
        "offscreen": bool(control.IsOffscreen),
        "enabled": bool(control.IsEnabled),
        "patterns": supported_patterns(control) if include_patterns else [],
    }
    if include_values:
        try:
            value_pattern = control.GetPattern(auto.PatternId.ValuePattern)
            if value_pattern is not None:
                value = getattr(value_pattern, "Value", None)
                item["value"] = redact_text(value) if redact and isinstance(value, str) else value
        except Exception as exc:
            item["value_error"] = type(exc).__name__
    return item


def walk(
    control: auto.Control,
    args: argparse.Namespace,
    depth: int,
    path: str,
    items: list[dict[str, Any]],
    errors: list[dict[str, Any]],
) -> None:
    if len(items) >= args.max_nodes:
        return
    try:
        items.append(
            collect_node(
                control,
                depth=depth,
                path=path,
                include_patterns=not args.no_patterns,
                include_values=args.include_values,
                redact=args.redact,
            )
        )
    except Exception as exc:
        errors.append({"path": path, "error": type(exc).__name__, "message": str(exc)})
        return

    if depth >= args.max_depth:
        return
    try:
        children = control.GetChildren()
    except Exception as exc:
        errors.append({"path": path, "stage": "children", "error": type(exc).__name__, "message": str(exc)})
        return
    for index, child in enumerate(children):
        walk(child, args, depth + 1, f"{path}.{index}", items, errors)


def summarize(items: list[dict[str, Any]], errors: list[dict[str, Any]], window: auto.Control) -> str:
    lines: list[str] = []
    rect = rect_tuple(window)
    lines.append(f"时间: {datetime.now().isoformat(timespec='seconds')}")
    lines.append(f"窗口: pid={window.ProcessId} hwnd={int(window.NativeWindowHandle):#x} title={window.Name!r} class={window.ClassName!r} rect={rect}")
    lines.append(f"节点总数: {len(items)}  错误数: {len(errors)}")
    lines.append("")

    counts = Counter(item["control_type"] for item in items)
    lines.append("控件类型分布:")
    for control_type, count in counts.most_common():
        lines.append(f"  {control_type}: {count}")
    lines.append("")

    keyword_hits: list[dict[str, Any]] = []
    for item in items:
        haystack = " ".join(
            str(item.get(key) or "") for key in ("name", "class_name", "automation_id")
        )
        if any(keyword in haystack for keyword in KEYWORDS):
            keyword_hits.append(item)

    lines.append(f"关键词命中: {len(keyword_hits)}")
    for item in keyword_hits[:80]:
        lines.append(
            f"  depth={item['depth']} path={item['path']} type={item['control_type']} "
            f"class={item['class_name']!r} name={item['name']!r} rect={item['rect']} patterns={item['patterns']}"
        )
    if len(keyword_hits) > 80:
        lines.append(f"  ... 其余 {len(keyword_hits) - 80} 条见 JSONL")
    lines.append("")

    id_nodes = [item for item in items if item.get("automation_id")]
    lines.append(f"非空 AutomationId 节点: {len(id_nodes)}")
    for item in id_nodes[:40]:
        lines.append(
            f"  depth={item['depth']} path={item['path']} type={item['control_type']} "
            f"class={item['class_name']!r} aid={item['automation_id']!r} name={item['name']!r}"
        )
    if len(id_nodes) > 40:
        lines.append(f"  ... 其余 {len(id_nodes) - 40} 条见 JSONL")
    lines.append("")

    text_like = [
        item
        for item in items
        if item["control_type"] in ("TextControl", "DocumentControl", "EditControl")
        and isinstance(item.get("name"), str)
        and len(item["name"]) >= 8
    ]
    lines.append(f"疑似消息文本节点: {len(text_like)}")
    if not text_like and len(items) < 20:
        lines.append("提示: 未检测到消息文本，QQ 可能未以 --force-renderer-accessibility 启动，或目标窗口未打开。")
    lines.append("")

    if errors:
        lines.append("采集错误:")
        for error in errors[:40]:
            lines.append(f"  {error}")
        if len(errors) > 40:
            lines.append(f"  ... 其余 {len(errors) - 40} 条见 JSONL")
    return "\n".join(lines)


def dump_window(
    window: auto.Control,
    args: argparse.Namespace,
    out_dir: Path,
    sequence: int,
) -> tuple[Path, Path, int]:
    items: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    walk(window, args, depth=0, path="0", items=items, errors=errors)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    pid = window.ProcessId
    base = f"m0_{stamp}_{pid}_{sequence}"
    jsonl_path = out_dir / f"{base}.jsonl"
    summary_path = out_dir / f"{base}.txt"

    meta = {
        "kind": "window",
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "pid": pid,
        "hwnd": int(window.NativeWindowHandle),
        "title": window.Name,
        "class_name": window.ClassName,
        "rect": rect_tuple(window),
        "process_path": process_path(pid),
        "node_count": len(items),
        "error_count": len(errors),
    }

    with jsonl_path.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(meta, ensure_ascii=False) + "\n")
        for item in items:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
        for error in errors:
            handle.write(json.dumps({"kind": "error", **error}, ensure_ascii=False) + "\n")

    summary = summarize(items, errors, window)
    summary_path.write_text(summary, encoding="utf-8")
    print(summary)
    print(f"\nJSONL: {jsonl_path}")
    print(f"摘要:  {summary_path}")
    return jsonl_path, summary_path, len(items)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="M0 QQ UIA 只读取证工具")
    parser.add_argument("--pid", type=int, action="append", help="只匹配指定进程 ID，可重复")
    parser.add_argument("--hwnd", type=lambda value: int(value, 0), help="直接指定窗口句柄，支持 0x 前缀")
    parser.add_argument("--title-contains", default=None, help="窗口标题包含的文本")
    parser.add_argument("--class-contains", default="Chrome_WidgetWin", help="窗口类名包含的文本，默认 Chrome_WidgetWin")
    parser.add_argument("--process-name", default="QQ.exe", help="进程文件名，默认 QQ.exe；传空字符串表示不过滤")
    parser.add_argument("--out-dir", default="artifacts/m0", help="输出目录，默认 artifacts/m0")
    parser.add_argument("--max-depth", type=int, default=40, help="最大递归深度，默认 40")
    parser.add_argument("--max-nodes", type=int, default=5000, help="最大节点数，默认 5000")
    parser.add_argument("--no-patterns", action="store_true", help="不探测 UIA Pattern，加快 dump")
    parser.add_argument("--include-values", action="store_true", help="读取 ValuePattern 的值，可能包含聊天文本")
    parser.add_argument("--redact", action="store_true", help="对 Name/Value 做哈希脱敏，默认关闭")
    parser.add_argument("--focus", action="store_true", help="dump 前用 UIA SetFocus 聚焦目标窗口；虚拟列表只有聚焦后才暴露消息行")
    parser.add_argument("--settle-ms", type=int, default=800, help="--focus 后等待毫秒数，默认 800")
    parser.add_argument("--once", action="store_true", help="只 dump 一次后退出；非交互终端默认启用")
    return parser.parse_args()


def main() -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    args = parse_args()
    if not args.process_name:
        args.process_name = None

    set_dpi_awareness()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    print("M0 UIA 取证：只读，不会点击或输入。")
    if not args.redact:
        print("注意: 输出可能包含群聊文本，仅保存在本地，不要上传或提交。")
    print()

    windows = window_rows(args)
    if not windows:
        print("没有匹配到窗口。请确认 QQ 已启动、目标群窗口已打开，或调整 --pid/--title-contains。")
        return 2

    selected = select_window(windows, args)
    if selected is None:
        print("未选择窗口。")
        return 2
    print(f"已选择: pid={selected.ProcessId} hwnd={int(selected.NativeWindowHandle):#x} title={selected.Name!r}")

    target = selected
    interactive = not args.once and sys.stdin.isatty()
    sequence = 1
    while True:
        if args.focus:
            try:
                hwnd = int(target.NativeWindowHandle)
                target.SetFocus()
                time.sleep(max(0, args.settle_ms) / 1000)
                # 重新从句柄创建控件，避免沿用聚焦前的 UIA 缓存。
                refreshed = auto.ControlFromHandle(hwnd)
                if refreshed is not None:
                    target = refreshed
                foreground = auto.GetForegroundControl()
                print(
                    f"已聚焦目标窗口，等待 {args.settle_ms}ms 让虚拟列表暴露消息行；"
                    f"当前前台={foreground.Name if foreground else None!r}"
                )
            except Exception as exc:
                print(f"聚焦失败：{type(exc).__name__}: {exc}")
        dump_window(target, args, out_dir, sequence)
        sequence += 1
        if not interactive:
            break
        print("\n回车重新 dump；输入 l 重新列出窗口；输入 q 退出。")
        try:
            command = input("> ").strip().lower()
        except EOFError:
            break
        if command == "q":
            break
        if command == "l":
            windows = window_rows(args)
            print_windows(windows, args)
            selected = select_window(windows, args)
            if selected is None:
                break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
