# -*- coding: utf-8 -*-
"""wxhook.automation.audit — 自动化动作的流水账（logs/automation.jsonl，一行一条 JSON）。

记的是"回复了什么 / 为什么没回复 / 定时任务每一步 / 掉线通知发了没有"，出问题时拿它对账。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time


class AuditLog:
    def __init__(self, path: str, clock=time.time):
        self.path = path
        self._clock = clock
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def log(self, kind: str, **fields) -> dict:
        """追加一条记录并原样返回。写失败只打印，不能影响正在做的动作。"""
        rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._clock())), "kind": kind, **fields}
        line = json.dumps(rec, ensure_ascii=False, default=str) + "\n"
        with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError as e:
                print("[automation] 流水账写入失败（%s: %s）" % (type(e).__name__, e), file=sys.stderr, flush=True)
        return rec

    def tail(self, limit: int = 100) -> list:
        """最近若干条（旧的在前），给界面排查用。"""
        if not os.path.exists(self.path):
            return []
        with self._lock:
            with open(self.path, "rb") as f:
                lines = f.read().splitlines()
        out = []
        for raw in lines[-limit:]:
            try:
                out.append(json.loads(raw.decode("utf-8", "replace")))
            except ValueError:
                continue
        return out


__all__ = ["AuditLog"]
