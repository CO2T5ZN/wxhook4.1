# -*- coding: utf-8 -*-
"""wxhook.messages — 消息库（message_0.db 等）的解密读取与解析。

数据来源：用 hook 到的密钥解密的 message_N.db 副本。每个会话一张表 `Msg_<md5(username)>`；
发言人 id 通过 `Name2Id` 表（rowid → user_name）还原。
"""
from __future__ import annotations

import glob
import hashlib
import os
import shutil
import sqlite3
import tempfile
import threading

from . import db as dbmod
from .parser import ParsedMessage, parse_message

MSG_TABLE_PREFIX = "Msg_"


def table_name(username: str) -> str:
    return MSG_TABLE_PREFIX + hashlib.md5(username.encode("utf-8")).hexdigest()


class MessageStore:
    """解密 message_N.db 的副本并提供查询。refresh() 重新拷贝+解密（message_0.db 约 110 MB）。

    refresh() 会记住库文件（含 -wal）的大小和修改时间，没变化时直接复用上次的解密副本。
    """

    def __init__(self, storage_root: str, keys, cache_dir: str | None = None):
        self.storage_root = storage_root
        self.keys = list(keys)
        self.cache_dir = cache_dir or os.path.join(tempfile.gettempdir(), "wxhook_cache")
        self.plain_paths: list[str] = []
        self._conns: dict[str, sqlite3.Connection] = {}
        self._sig = None
        self.lock = threading.RLock()      # refresh() 会关连接、覆盖文件；多线程时和查询一起持有这把锁

    def _signature(self, src_dir: str) -> tuple:
        sig = []
        for src in sorted(glob.glob(os.path.join(src_dir, "message_*.db"))):
            for p in (src, src + "-wal"):
                try:
                    st = os.stat(p)
                    sig.append((p, st.st_size, int(st.st_mtime)))
                except OSError:
                    sig.append((p, -1, 0))
        return tuple(sig)

    def refresh(self, force: bool = False) -> list[str]:
        """重新做一致性快照并解密全部 message_*.db；旧的明文镜像先关闭连接再覆盖。库文件没变时直接返回。"""
        with self.lock:
            return self._refresh(sig_force=force)

    def _refresh(self, sig_force: bool) -> list[str]:
        src_dir = os.path.join(self.storage_root, "message")
        os.makedirs(self.cache_dir, exist_ok=True)
        force = sig_force
        sig = self._signature(src_dir)      # 在快照之前取：快照期间有写入只会导致下次多解密一遍
        if not force and sig == self._sig and self.plain_paths and all(os.path.exists(p) for p in self.plain_paths):
            return self.plain_paths
        results = []
        for src in sorted(glob.glob(os.path.join(src_dir, "message_*.db"))):
            raw, wal = dbmod.snapshot(src)
            if not raw or len(raw) < dbmod.PAGE:
                continue
            key = None
            for k in self.keys:
                kb = bytes.fromhex(k) if isinstance(k, str) else bytes(k)
                if dbmod.verify_key(raw[:dbmod.PAGE], kb):
                    key = kb
                    break
            if key is None:
                continue
            results.append((src, dbmod.decrypt_db_bytes(raw, key, wal)))
        for c in self._conns.values():
            c.close()
        self._conns = {}
        out = []
        for src, img in results:
            base = os.path.basename(src)
            plain = os.path.join(self.cache_dir, base.replace(".db", "") + "_plain.db")
            with open(plain, "wb") as f:
                f.write(img)
            out.append(plain)
        self.plain_paths = out
        self._sig = sig
        return out

    def conn(self, plain_path: str) -> sqlite3.Connection:
        c = self._conns.get(plain_path)
        if c is None:
            # 连接会跨线程使用（HTTP 线程、WS 图片线程）；串行化靠 self.lock
            c = sqlite3.connect(plain_path, check_same_thread=False)
            c.row_factory = sqlite3.Row
            self._conns[plain_path] = c
        return c

    def find_table(self, username: str) -> tuple[sqlite3.Connection, str] | None:
        with self.lock:
            if not self.plain_paths:
                self.refresh()
            t = table_name(username)
            for p in self.plain_paths:
                c = self.conn(p)
                if c.execute("select 1 from sqlite_master where type='table' and name=?", (t,)).fetchone():
                    return c, t
            return None

    def rows(self, username: str, since_local_id: int = 0, limit: int = 50) -> list:
        with self.lock:
            return self._rows(username, since_local_id, limit)

    def _rows(self, username: str, since_local_id: int, limit: int) -> list:
        loc = self.find_table(username)
        if loc is None:
            return []
        c, t = loc
        return c.execute('select * from "%s" where local_id > ? order by local_id limit ?' % t,
                         (since_local_id, limit)).fetchall()

    def latest(self, username: str, limit: int = 20) -> list:
        """最近的 limit 条（按 local_id 升序）。

        解密副本可能是"拷贝瞬间"的不一致镜像（微信正在写 WAL，sqlite 报 malformed），此时重新拷贝解密后重试一次。
        """
        for attempt in (1, 2):
            with self.lock:
                loc = self.find_table(username)
                if loc is None:
                    return []
                c, t = loc
                try:
                        return c.execute('select * from "%s" order by local_id desc limit ?' % t, (limit,)).fetchall()[::-1]
                except sqlite3.DatabaseError:
                    if attempt == 2:
                        raise
                    self.refresh(force=True)
        return []

    def max_local_id(self, username: str) -> int:
        with self.lock:
            loc = self.find_table(username)
            if loc is None:
                return 0
            c, t = loc
            r = c.execute('select max(local_id) from "%s"' % t).fetchone()
        return int(r[0] or 0)

    def parse(self, username: str, row, self_wxid: str = "") -> ParsedMessage:
        with self.lock:
            return self._parse(username, row, self_wxid)

    def _parse(self, username: str, row, self_wxid: str) -> ParsedMessage:
        loc = self.find_table(username)
        sender = ""
        if loc is not None:
            r = loc[0].execute("select user_name from Name2Id where rowid=?", (row["real_sender_id"],)).fetchone()
            if r and r[0]:
                sender = r[0]
        return parse_message(username, row["message_content"], row["source"], row["local_type"],
                             self_wxid=self_wxid, real_sender=sender)


__all__ = ["MessageStore", "table_name"]
