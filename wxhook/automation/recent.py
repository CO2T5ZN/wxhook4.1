# -*- coding: utf-8 -*-
"""wxhook.automation.recent — 最近消息缓冲（内存环形，默认 500 条）与消息面板的展示字段。

面板要显示什么由 to_row 决定，客户端只负责排版：
  文本 → text；图片 → image{url, width, height}；文件 → file_name；
  链接 / 小程序 / 引用 / 系统消息 → summary（有补充说明再给 desc）；
  语音、表情、视频、位置等没有可显示内容的类型只给 kind，客户端显示"语音"或"不支持该内容"。
缓冲从服务启动后开始记，不补历史（读库有十几秒延迟且要全量解密）。
"""
from __future__ import annotations

import threading
import time
from collections import deque
from urllib.parse import urlencode


def _fmt_time(create_time) -> str:
    try:
        ts = int(create_time or 0)
    except (TypeError, ValueError):
        return ""
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts > 0 else ""


def image_url(chat: str, svrid: str) -> str | None:
    """面板缩略图地址（走 GET /api/image）。本机刚发出的图片还没有服务器 ID，给不了地址。"""
    if not chat or not svrid or svrid == "0":
        return None
    return "/api/image?" + urlencode({"to": chat, "svrid": svrid, "variant": "best"})


def to_row(m: dict, name=lambda wxid: "") -> dict:
    """一条解析后的消息事件 → 面板的一行。name 把 wxid 换成显示名（备注 > 昵称），换不到就原样显示 wxid。"""
    kind = m.get("kind") or "other"
    chat = m.get("username") or ""
    mine = m.get("direction") == "out"
    sender_id = m.get("sender") or ""
    image, file = m.get("image") or {}, m.get("file") or {}
    link, quote = m.get("link") or {}, m.get("quote") or {}
    svrid = str(m.get("svrid") or "")
    row = {"time": m.get("wall") or _fmt_time(m.get("create_time")),
           "chat": name(chat) or chat, "chat_id": chat,
           "source": "group" if chat.endswith("@chatroom") else "private",
           "sender": "我" if mine else (name(sender_id) or sender_id or chat), "sender_id": sender_id, "self": mine,
           "kind": kind, "text": "", "summary": None, "desc": None, "file_name": None, "image": None, "svrid": svrid}
    if kind == "text":
        row["text"] = m.get("text") or ""
    elif kind == "quote":
        who = name(quote.get("from_user") or "") or quote.get("display_name") or quote.get("from_user") or ""
        row["summary"] = "回复 %s：%s" % (who, m.get("text") or "") if who else (m.get("text") or "")
        row["desc"] = quote.get("content") or None
    elif kind == "link":
        row["summary"] = link.get("title") or m.get("text") or None
        row["desc"] = link.get("description") or link.get("url") or None
    elif kind == "miniprogram":
        row["summary"] = link.get("title") or m.get("text") or None
        row["desc"] = link.get("description") or None
    elif kind in ("system", "chat_history", "revoke"):
        row["summary"] = m.get("text") or None
    elif kind == "file":
        row["file_name"] = file.get("name") or m.get("file_name") or m.get("text") or "文件"
    elif kind == "image":
        row["image"] = {"url": image_url(chat, svrid),
                        "width": int(image.get("width") or 0), "height": int(image.get("height") or 0)}
    return row


class RecentMessages:
    """最近消息的环形缓冲，并给 AI 回复提供同一会话的上下文。"""

    def __init__(self, maxlen: int = 500, clock=time.time):
        self._items: deque = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._clock = clock

    def add(self, msg: dict) -> None:
        with self._lock:
            self._items.append((self._clock(), msg))

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def list(self, limit: int = 50, source: str = "all", name=lambda wxid: "") -> list:
        """面板用的行，最新的在最前面。source：all / group / private。"""
        with self._lock:
            items = [(t, m) for t, m in self._items
                     if source == "all" or (m.get("username") or "").endswith("@chatroom") == (source == "group")]
        items.reverse()
        return [to_row(m, name) for _, m in items[:max(0, limit)]]

    def context(self, chat: str, limit: int = 10, max_age: float = 1800.0, now: float | None = None,
                content_of=lambda m: m.get("text") or "") -> list:
        """某个会话最近的消息，整理成大模型的对话格式：对方的话是 user，本机发出的是 assistant。

        只取 max_age 秒内、最近 limit 条文本类消息，旧的在前。
        """
        now = self._clock() if now is None else now
        with self._lock:
            items = [(t, m) for t, m in self._items if t >= now - max_age and (m.get("username") or "") == chat
                     and m.get("direction") in ("in", "out") and m.get("kind") in ("text", "quote")]
        out = []
        for _, m in items[-max(0, limit):]:
            text = (content_of(m) or "").strip()
            if text:
                out.append({"role": "assistant" if m["direction"] == "out" else "user", "content": text})
        return out


class NameResolver:
    """wxid → 显示名（备注 > 昵称）。联系人库要解密，读不到（没有密钥、库被占用）时一律回退成 wxid。"""

    REFRESH = 300.0

    def __init__(self, client, clock=time.time):
        self._client = client
        self._clock = clock
        self._names: dict = {}
        self._at: float | None = None
        self._lock = threading.Lock()

    def refresh(self, force: bool = False) -> int:
        """重新读联系人库，返回名字数量；不到间隔或读失败就保持现状。"""
        if not force and self._at is not None and self._clock() - self._at < self.REFRESH:
            return len(self._names)
        try:
            cmap = self._client.contacts.contact_map()
            names = {u: c.display_name for u, c in cmap.items() if c.display_name}
        except Exception:  # noqa: BLE001 - 没有密钥 / 库读不到：用上次的名字，没有就显示 wxid
            self._at = self._clock()
            return len(self._names)
        with self._lock:
            self._names, self._at = names, self._clock()
        return len(names)

    def name(self, wxid: str) -> str:
        with self._lock:
            return self._names.get(wxid, "")


__all__ = ["RecentMessages", "NameResolver", "to_row", "image_url"]
