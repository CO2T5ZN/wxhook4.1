# -*- coding: utf-8 -*-
"""wxhook.files — 文件消息的按需保存：从微信自己的文件缓存（msg\\file\\<年-月>\\<文件名>，明文）
定位某条文件消息已下载的文件，拷贝到指定目录并返回路径。

收到的文件消息默认不落盘（和图片一样只推事件）；微信只在界面点击下载（或命中自动下载设置）时
才把文件放进自己的缓存。这里提供的是"查询 + 拷贝"，不触发下载（hook 触发下载未开放）。
"""
from __future__ import annotations

import os
import re
import shutil
import time

from .parser import ParsedMessage


class FileError(RuntimeError):
    pass


def file_dir(storage_root: str) -> str:
    """微信的文件缓存目录：<数据根>\\msg\\file（storage_root 是 ...\\db_storage）。"""
    return os.path.join(os.path.dirname(storage_root), "msg", "file")


def _safe_name(name: str) -> str:
    # 缓存里的文件名微信自己写过，查询时只需要容忍路径分隔符差异
    return os.path.basename(name)


class FileStore:
    def __init__(self, root: str, client, storage_root: str, out_dir: str | None = None):
        self.root = root
        self.client = client
        self.storage_root = storage_root
        self.cache_dir = file_dir(storage_root)
        self.out_dir = out_dir or os.path.join(root, "files")

    def _row(self, chat: str, svrid: str, wait: float):
        """按 svrid 直接查消息行（本地库写入解密副本有延迟时轮询等待）。"""
        ms = self.client.messages
        deadline = time.time() + max(0.0, wait)
        while True:
            with ms.lock:
                ms.refresh()
                loc = ms.find_table(chat)
                row = None
                if loc is not None:
                    row = loc[0].execute('select * from "%s" where server_id = ? limit 1' % loc[1], (int(svrid),)).fetchone()
            if row is not None or time.time() >= deadline:
                return row
            time.sleep(2.0)

    def locate(self, chat: str, svrid: str, wait: float = 0.0) -> dict:
        """定位某条文件消息已下载的缓存文件。

        返回 {"path": 缓存绝对路径, "name": 文件名, "size": 字节数, "downloaded": True}；
        未下载 / 未定位到时抛 FileError（含指引）。
        """
        row = self._row(chat, svrid, wait)
        if row is None:
            raise FileError("message %s not found in the local database for %s yet" % (svrid, chat))
        d = dict(row)
        p: ParsedMessage = self.client.messages.parse(chat, row, self.client.self_wxid)
        if p.kind != "file" or not p.file:
            raise FileError("message %s is not a file message (kind=%s)" % (svrid, p.kind))
        name = _safe_name(p.file.name)
        create_time = int(d.get("create_time") or 0)
        # 缓存目录按 <年-月> 组织；优先消息创建时间的月份，找不到再全量搜
        months = [time.strftime("%Y-%m", time.localtime(create_time))] if create_time else []
        try:
            months += sorted(os.listdir(self.cache_dir), reverse=True)
        except FileNotFoundError:
            months = []
        seen = set()
        for m in months:
            if m in seen:
                continue
            seen.add(m)
            dd = os.path.join(self.cache_dir, m)
            if not os.path.isdir(dd):
                continue
            matches = [os.path.join(dd, f) for f in os.listdir(dd)
                       if f == name or f.startswith(os.path.splitext(name)[0] + "(")]
            if matches:
                # 同名多条消息时会带 (N) 后缀；取最新的一份
                best = max(matches, key=lambda p: os.path.getmtime(p))
                return {"path": os.path.abspath(best), "name": os.path.basename(best), "orig_name": name,
                        "size": os.path.getsize(best), "downloaded": True, "chat": chat, "svrid": str(svrid)}
        raise FileError("file %r of message %s is not in WeChat's file cache yet "
                        "(在界面里点一次下载；收到的文件下载后才会进 msg/file/ 缓存)" % (name, svrid))

    def save(self, chat: str, svrid: str, out_dir: str | None = None, wait: float = 0.0) -> dict:
        """按需保存：定位缓存文件并拷贝到 out_dir（不给则存 <root>\\files\\<会话>\\），返回本地路径等信息。"""
        info = self.locate(chat, svrid, wait)
        if out_dir is None:
            d = os.path.join(self.out_dir, re.sub(r'[\\/:*?"<>|]', "_", chat))
        else:
            d = str(out_dir)
        os.makedirs(d, exist_ok=True)
        stem, ext = os.path.splitext(info["orig_name"])
        dst = os.path.join(d, info["orig_name"])
        n = 1
        while os.path.abspath(dst) != os.path.abspath(info["path"]) and os.path.exists(dst):
            dst = os.path.join(d, "%s(%d)%s" % (stem, n, ext))
            n += 1
        if os.path.abspath(dst) != os.path.abspath(info["path"]):
            shutil.copy2(info["path"], dst)
        return {"path": os.path.abspath(dst), "name": info["orig_name"], "size": info["size"],
                "chat": chat, "svrid": str(svrid)}
