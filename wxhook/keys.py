# -*- coding: utf-8 -*-
"""wxhook.keys — 数据库密钥缓存的读取与校验（网关 research/gateway.py 和环境检测 wxhook.envcheck 共用）。

密钥按 wxid 缓存在 logs/keys/<wxid>/dbkeys_map.json：{库文件相对路径: {"key": 64 位十六进制, "src": …, "ts": …}}。
缓存的密钥可能失效（微信升级、换账号后重新派生），所以用之前都要拿对应库的首页校验一遍。
"""
from __future__ import annotations

import glob
import json
import os
from pathlib import Path

from . import db as dbmod

PAGE = 4096   # 库文件首页：verify_key 用它判断密钥归属


def load_db_pages(storage: str) -> list[tuple[str, bytes]]:
    """数据目录下每个 .db 的首 4096 字节：(相对路径, 首页)。读不到或不足一页的跳过。"""
    dbs = []
    for p in sorted(glob.glob(os.path.join(storage, "**", "*.db"), recursive=True)):
        try:
            with open(p, "rb") as f:
                page1 = f.read(PAGE)
            if len(page1) == PAGE:
                dbs.append((os.path.relpath(p, storage), page1))
        except OSError:
            pass
    return dbs


def valid_key_map(path: str, db_pages: dict) -> dict:
    """读密钥映射，只保留仍能解密当前库的条目（解密失效的丢弃）。"""
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
        for rel, v in cached.items():
            page1 = db_pages.get(rel)
            try:
                ok = isinstance(v, dict) and page1 is not None and dbmod.verify_key(page1, bytes.fromhex(v["key"]))
            except (KeyError, TypeError, ValueError):   # 条目残缺 / 十六进制非法
                ok = False
            if ok:
                out[rel] = v
    return out


def load_valid_keys(root: str, wxid: str, db_pages: dict) -> tuple[dict, str | None]:
    """某个 wxid 当前可用的密钥映射，返回 (映射, 迁移说明或 None)。

    先看 logs/keys/<wxid>/dbkeys_map.json；没有可用的再看旧位置 logs/dbkeys_map.json，旧位置可用就迁移到新位置。
    """
    kdir = dbmod.keys_dir(root, wxid)
    os.makedirs(kdir, exist_ok=True)
    map_path = os.path.join(kdir, "dbkeys_map.json")
    keymap = valid_key_map(map_path, db_pages)
    note = None
    if not keymap:
        keymap = valid_key_map(os.path.join(root, "logs", "dbkeys_map.json"), db_pages)
        if keymap:
            Path(map_path).write_text(json.dumps(keymap, indent=2), encoding="utf-8")
            note = "migrated %d legacy keys -> %s" % (len(keymap), map_path)
    return keymap, note
