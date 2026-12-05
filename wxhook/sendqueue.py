# -*- coding: utf-8 -*-
"""wxhook.sendqueue — 发送队列与全局限速器。

发消息不直接调用微信，而是进入一个全局 FIFO 队列，由单个派发线程按限速规则逐条发送：

- 单会话（与上一条同会话）：间隔随机 1~2 秒
- 跨会话（与上一条不同会话）：间隔随机 3~4 秒
- 间隔从上一条**发送完成**的时刻起算；服务刚启动的第一条立即发送

限速器是全局共享的（所有会话、所有接口调用共用一个队列），保证任意时刻只有一条消息在发送。
"""
from __future__ import annotations

import itertools
import random
import threading
import time

_rng = random.SystemRandom()   # 限速抖动也走系统级随机源
from typing import Callable


def next_delay(prev_chat: str | None, chat: str,
               same: tuple[float, float] = (1.0, 2.0),
               cross: tuple[float, float] = (3.0, 4.0)) -> float:
    """与上一条消息之间的间隔：同会话 1~2 秒随机，跨会话 3~4 秒随机。"""
    return _rng.uniform(*same) if prev_chat == chat else _rng.uniform(*cross)


class SendQueue:
    """全局发送队列。send_fn(kind, args) 执行实际发送，抛异常视为该条失败。"""

    def __init__(self, send_fn: Callable,
                 same: tuple[float, float] = (1.0, 2.0), cross: tuple[float, float] = (3.0, 4.0),
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self._send_fn = send_fn
        self._same, self._cross = same, cross
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._items: dict[str, dict] = {}
        self._order: list[str] = []
        self._counter = itertools.count(1)
        self._last_chat: str | None = None
        self._last_done: float | None = None
        self._thread: threading.Thread | None = None

    # ---- 对外接口 ----
    def enqueue(self, kind: str, args: dict) -> dict:
        """入队并立即返回 {"id", "position"}。args 里必须带 to（用于限速）。"""
        with self._cv:
            iid = "s%06d" % next(self._counter)
            self._items[iid] = {"id": iid, "kind": kind, "args": dict(args), "state": "queued",
                                "to": args.get("to"), "result": None, "error": None,
                                "enqueued_at": time.time(), "started_at": None, "done_at": None}
            self._order.append(iid)
            position = sum(1 for x in self._order if self._items[x]["state"] == "queued")
            self._cv.notify()
        return {"id": iid, "position": position}

    def get(self, iid: str) -> dict | None:
        with self._lock:
            item = self._items.get(iid)
            return dict(item) if item else None

    def snapshot(self) -> dict:
        """全部条目的简要视图（排队中 / 发送中 / 最近结果）。"""
        with self._lock:
            items = [self._brief(self._items[i]) for i in self._order]
        queued = [x for x in items if x["state"] == "queued"]
        running = [x for x in items if x["state"] == "running"]
        done = [x for x in items if x["state"] in ("sent", "failed")][-50:]
        return {"queued": queued, "running": running, "done": done}

    @staticmethod
    def _brief(item: dict) -> dict:
        return {k: item[k] for k in ("id", "kind", "to", "state", "error", "enqueued_at", "started_at", "done_at")}

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="wxhook-send-queue", daemon=True)
            self._thread.start()

    def stop(self):
        t = self._thread
        if t is not None:
            self._stop_flag = True
            with self._cv:
                self._cv.notify()

    _stop_flag = False

    # ---- 派发线程 ----
    def _run(self):
        while not self._stop_flag:
            with self._lock:
                item = next((self._items[i] for i in self._order if self._items[i]["state"] == "queued"), None)
                prev_chat, prev_done = self._last_chat, self._last_done
            if item is None:
                time.sleep(0.1)      # 空闲轮询用真实 sleep，不混入限速等待的记录
                continue
            if prev_done is None:
                wait = 0.0                                   # 队列的第一条立即发
            else:
                if "planned_delay" not in item:              # 每条消息只摇一次随机数，避免轮询期间反复重摇
                    item["planned_delay"] = next_delay(prev_chat, item["to"], self._same, self._cross)
                wait = max(0.0, prev_done + item["planned_delay"] - self._clock())
            if wait > 0:
                self._sleep(wait)
                continue
            with self._lock:
                if item["state"] != "queued":                # 期间被取消/清空
                    continue
                item["state"] = "running"
                item["started_at"] = time.time()
            try:
                result = self._send_fn(item["kind"], item["args"])
                ok, err = True, None
            except Exception as e:  # noqa: BLE001 - 失败要落到条目状态里，不能让派发线程退出
                result, ok, err = None, False, "%s: %s" % (type(e).__name__, e)
            with self._lock:
                item["state"] = "sent" if ok else "failed"
                item["result"] = result
                item["error"] = err
                item["done_at"] = time.time()
                self._last_chat = item["to"]
                self._last_done = self._clock()
