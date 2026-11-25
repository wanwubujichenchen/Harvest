"""主窗口会话导航：聊天头部、会话项与群名读取。"""

from __future__ import annotations

from typing import Any

from qqred.adapters.window import find_descendant, get_children

SESSION_LIST_CLASS = "recent-contact-list"
SESSION_ITEM_CLASS = "recent-contact-item"
CHAT_HEADER_CLASS = "chat-header__contact-name"


def chat_header(window: Any) -> str | None:
    """返回当前会话名称；不在聊天页时返回 None。"""
    node = find_descendant(
        window,
        lambda child: CHAT_HEADER_CLASS in (child.ClassName or ""),
        max_depth=25,
    )
    if node is None:
        return None
    return (node.Name or "").strip() or None


def session_items(window: Any) -> list[Any]:
    area = find_descendant(
        window,
        lambda child: SESSION_LIST_CLASS in (child.ClassName or ""),
        max_depth=25,
    )
    if area is None:
        return []
    return [
        item
        for item in get_children(area)
        if SESSION_ITEM_CLASS in (item.ClassName or "")
    ]


def session_name(item: Any) -> str | None:
    """会话项的第一段非空文本即会话/群名。"""
    text = find_descendant(
        item,
        lambda child: child.ControlTypeName == "TextControl"
        and bool((child.Name or "").strip()),
        max_depth=6,
    )
    if text is None:
        return None
    return (text.Name or "").strip() or None


def session_names(window: Any) -> list[str]:
    names: list[str] = []
    for item in session_items(window):
        name = session_name(item)
        if name and name not in names:
            names.append(name)
    return names
