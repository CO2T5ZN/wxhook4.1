# -*- coding: utf-8 -*-
"""wxhook.contacts — 联系人 / 群 / 群成员查询（数据来源：用 hook 到的密钥解密的 contact.db）。"""
from __future__ import annotations

import glob
import os
import shutil
import sqlite3
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from . import db as dbmod


@dataclass
class Contact:
    username: str
    nickname: str = ""
    remark: str = ""
    alias: str = ""
    is_chatroom: bool = False
    local_type: int = 0

    @property
    def display_name(self) -> str:
        return self.remark or self.nickname or self.username

    def to_dict(self) -> dict:
        return dict(username=self.username, nickname=self.nickname, remark=self.remark, alias=self.alias,
                    display_name=self.display_name, is_chatroom=self.is_chatroom)


@dataclass
class ChatRoom:
    username: str
    display_name: str
    owner: str = ""
    members: list = None  # list[Contact]

    def to_dict(self) -> dict:
        return dict(username=self.username, display_name=self.display_name, owner=self.owner,
                    members=[m.to_dict() for m in (self.members or [])])


class ContactStore:
    """解密 contact.db 的副本并提供查询。refresh() 每次重新拷贝+解密（约 0.1 秒）。"""

    def __init__(self, storage_root: str, keys, cache_dir: str | None = None):
        self.storage_root = storage_root
        self.keys = list(keys)
        self.cache_dir = cache_dir or os.path.join(tempfile.gettempdir(), "wxhook_cache")
        os.makedirs(self.cache_dir, exist_ok=True)
        self.plain_path = os.path.join(self.cache_dir, "contact_plain.db")
        self._conn = None
        self._lock = threading.RLock()   # 接口线程和自动化引擎线程会同时查：同一个连接串行使用，重新解密时不被查询打断

    def refresh(self) -> str:
        with self._lock:
            return self._refresh()

    def _refresh(self) -> str:
        src_dir = os.path.join(self.storage_root, "contact")
        dst_dir = os.path.join(self.cache_dir, "contact")
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, "contact.db")
        shutil.copyfile(os.path.join(src_dir, "contact.db"), dst)
        wal = None
        if os.path.exists(os.path.join(src_dir, "contact.db-wal")):
            shutil.copyfile(os.path.join(src_dir, "contact.db-wal"), dst + "-wal")
            wal = dst + "-wal"
        key = dbmod.find_key(dst, self.keys)
        if not key:
            raise RuntimeError("no database key for contact.db")
        img = dbmod.decrypt_db_image(dst, key, wal)
        Path(self.plain_path).write_bytes(img)
        if self._conn is not None:
            self._conn.close()
        self._conn = None
        return self.plain_path

    @property
    def conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                if not os.path.exists(self.plain_path):
                    self._refresh()
                # check_same_thread=False：连接由多个线程共用，访问都收在上面这把锁里
                self._conn = sqlite3.connect(self.plain_path, check_same_thread=False)
                self._conn.row_factory = sqlite3.Row
            return self._conn

    # ---- 查询 -------------------------------------------------------------
    def contacts(self, include_chatrooms: bool = True) -> list:
        with self._lock:
            rows = self.conn.execute("select username, nick_name, remark, alias, local_type, delete_flag from contact").fetchall()
        out = []
        for r in rows:
            if r["delete_flag"]:
                continue
            is_room = r["username"].endswith("@chatroom")
            if is_room and not include_chatrooms:
                continue
            out.append(Contact(r["username"], r["nick_name"] or "", r["remark"] or "", r["alias"] or "", is_room, r["local_type"] or 0))
        return out

    def contact_map(self) -> dict:
        return {ct.username: ct for ct in self.contacts()}

    def chatrooms(self, with_members: bool = True) -> list:
        with self._lock:
            return self._chatrooms(with_members)

    def _chatrooms(self, with_members: bool) -> list:
        c = self.conn
        cmap = self.contact_map()
        rooms = []
        for r in c.execute("select username, owner from chat_room"):
            username = r["username"]
            if username not in cmap:
                cmap[username] = Contact(username, is_chatroom=True)
            room = ChatRoom(username, cmap[username].display_name, r["owner"] or "", [])
            if with_members:
                rid = c.execute("select id from contact where username=?", (username,)).fetchone()
                if rid:
                    for (mid,) in c.execute("select member_id from chatroom_member where room_id=?", (rid[0],)):
                        u = c.execute("select username from name2id where rowid=?", (mid,)).fetchone()
                        if u and u[0]:
                            room.members.append(cmap.get(u[0]) or Contact(u[0]))
            rooms.append(room)
        return rooms

    def find(self, query: str) -> list:
        """按 wxid / 备注 / 昵称 模糊查找。"""
        q = query.lower()
        return [ct for ct in self.contacts()
                if q in ct.username.lower() or q in ct.nickname.lower() or q in ct.remark.lower() or q in ct.alias.lower()]

    def find_chatroom(self, query: str) -> list:
        q = query.lower()
        return [ct for ct in self.contacts() if ct.is_chatroom and (q in ct.username.lower() or q in ct.display_name.lower())]


__all__ = ["Contact", "ChatRoom", "ContactStore"]
