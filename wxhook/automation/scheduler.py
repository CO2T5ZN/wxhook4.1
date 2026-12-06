# -*- coding: utf-8 -*-
"""wxhook.automation.scheduler — 定时消息（一次性任务）。

到点后按联系人逐个发送，每个联系人按 文本 → 图片 → 文件 的顺序分别入队，等上一条有了结果再发下一条；
某一条失败，这个联系人后面的内容不再发（避免"文字发成功了、图片没发出去"还接着发文件），下一个联系人照常。
全部联系人处理完任务结束。

进度记在库里（每个联系人已入队的队列号），服务重启后据此续发：重启时正发到一半的那条会被发送队列标成失败，
这个联系人按失败处理，不会重复发。到点时服务没开：24 小时内补发，超过就作废。
"""
from __future__ import annotations

import os
import threading
import time

from .store import (RESULT_FAILED, RESULT_SENT, RESULT_TERMINAL, TASK_CANCELLED, TASK_DONE, TASK_FAILED,
                    TASK_PENDING, TASK_RUNNING)

PARTS = (("text", "text"), ("image", "image"), ("file", "file"))     # (消息类型, 任务里的字段名)，按发送顺序
GRACE = 24 * 3600.0                                                 # 错过定时时间多久之内还补发（秒）


def validate_task(run_at, text, image, file, contacts, now: float | None = None) -> tuple:
    """创建任务前的校验，返回整理后的 (run_at, text, image, file, contacts)；不合法抛 ValueError（原因可直接给界面看）。"""
    now = time.time() if now is None else now
    try:
        run_at = float(run_at)
    except (TypeError, ValueError):
        raise ValueError("定时时间格式不对") from None
    if run_at <= now:
        raise ValueError("定时时间必须晚于现在")
    text, image, file = (text or "").strip(), (image or "").strip(), (file or "").strip()
    if not text and not image and not file:
        raise ValueError("至少填写文本、图片、文件中的一种")
    ids = [str(c).strip() for c in (contacts or []) if c is not None and str(c).strip()]
    if not ids:
        raise ValueError("请选择至少一个联系人")
    contacts = list(dict.fromkeys(ids))
    for label, path in (("图片", image), ("文件", file)):
        if path and not os.path.isfile(path):
            raise ValueError("%s文件不存在：%s" % (label, path))
    return run_at, text, image, file, contacts


class Scheduler:
    def __init__(self, store, client, audit, *, clock=time.time, grace: float = GRACE):
        self._store = store
        self._client = client
        self._audit = audit
        self._clock = clock
        self._grace = grace
        self._lock = threading.RLock()
        self._tasks: dict = {}       # 执行中的任务：id → 任务字典
        self._index: dict = {}       # id → 当前联系人的下标
        self.recover()

    # ---- 续发 ----
    def recover(self) -> list:
        """把库里状态还是"执行中"的任务接回来（服务重启后调用），返回接回的任务 ID。"""
        with self._lock:
            self._tasks.clear()
            self._index.clear()
            for t in self._store.list_tasks(status=TASK_RUNNING, limit=100000):
                self._resume(t)
            return sorted(self._tasks)

    def _resume(self, t: dict) -> None:
        results = {r["wxid"]: r for r in self._store.list_results(t["id"])}
        index = len(t["contacts"])
        for i, c in enumerate(t["contacts"]):
            if results.get(c["wxid"], {}).get("state") not in RESULT_TERMINAL:
                index = i
                break
        self._tasks[t["id"]] = t
        self._index[t["id"]] = index

    # ---- 周期驱动 ----
    def tick(self, now: float | None = None) -> int:
        """引擎周期调用：开始到点的任务、推进执行中的任务。返回这次开始执行的任务数。"""
        now = self._clock() if now is None else now
        with self._lock:
            started = 0
            for t in self._store.due_tasks(now):
                if t["id"] not in self._tasks:
                    self._start(t, now)
                    started += 1
            for tid in list(self._tasks):
                self._advance(tid, now)
            return started

    def _start(self, t: dict, now: float) -> None:
        tid = t["id"]
        if now - t["run_at"] > self._grace:
            self._abort(t, now, "错过定时时间超过 %d 小时，没有补发" % round(self._grace / 3600))
            return
        for label, path in (("图片", t.get("image")), ("文件", t.get("file"))):
            if path and not os.path.isfile(path):
                self._abort(t, now, "%s文件不存在，没有发送：%s" % (label, path))
                return
        self._store.set_task_status(tid, TASK_RUNNING, started_at=now)
        self._audit.log("schedule", task=tid, event="start", contacts=len(t["contacts"]))
        self._tasks[tid] = t
        self._index[tid] = 0

    def _abort(self, t: dict, now: float, note: str) -> None:
        """任务整体作废：一个联系人都没发。"""
        tid = t["id"]
        self._store.set_task_status(tid, TASK_FAILED, note=note, started_at=now, finished_at=now)
        self._store.skip_remaining(tid, note, now)
        self._audit.log("schedule", task=tid, event="failed", error=note)

    def _advance(self, tid, now: float) -> None:
        """推进一个执行中的任务，直到遇到"还在排队 / 发送中"的消息为止。"""
        t = self._tasks.get(tid)
        if t is None:
            return
        contacts = t["contacts"]
        want = [(kind, t[f]) for kind, f in PARTS if t.get(f)]
        # 每一轮要么入队一条（随后必然在排队里停下），要么把一个联系人推到终态，所以循环有界
        for _ in range(len(contacts) + 1):
            i = self._index[tid]
            if i >= len(contacts):
                self._store.set_task_status(tid, TASK_DONE, finished_at=now)
                self._audit.log("schedule", task=tid, event="done")
                self._tasks.pop(tid, None)
                self._index.pop(tid, None)
                return
            c = contacts[i]
            res = self._store.get_result(tid, c["wxid"])
            if res is None:
                self._index[tid] = i + 1
                continue
            parts = res["parts"]
            if parts and parts[-1]["state"] not in ("sent", "failed"):
                item = self._queue_get(parts[-1]["id"])
                if item is not None and item.get("state") in ("queued", "running"):
                    return                                      # 还在排队 / 发送中，等下一次
                state = "sent" if item and item.get("state") == "sent" else "failed"
                error = None if state == "sent" else ((item or {}).get("error") or "发送队列里找不到这条消息")
                self._store.set_part_state(tid, c["wxid"], len(parts) - 1, state, error)
                if state == "failed":
                    self._finish_contact(tid, c, "failed", "发送失败：%s" % error, now)
                    continue
                parts[-1].update(state=state)
            if len(parts) >= len(want):
                self._finish_contact(tid, c, RESULT_SENT, None, now)
                continue
            kind, value = want[len(parts)]
            try:
                r = self._enqueue(kind, c["wxid"], value)
            except Exception as e:  # noqa: BLE001 - 入队失败（网关没连上、队列库被占用）：这个联系人按失败处理，继续下一个
                self._finish_contact(tid, c, RESULT_FAILED, "入队失败：%s: %s" % (type(e).__name__, e), now)
                continue
            self._store.append_part(tid, c["wxid"], kind, r["id"])
            return

    def _finish_contact(self, tid, c: dict, state: str, error, now: float) -> None:
        self._store.set_result(tid, c["wxid"], state, error=error, done_at=now)
        self._audit.log("schedule", task=tid, wxid=c["wxid"], event="failed" if state == RESULT_FAILED else "sent",
                        error=error)
        self._index[tid] += 1

    # ---- 发送队列 ----
    def _queue_get(self, queue_id: str):
        return self._client.queue().get(queue_id)

    def _enqueue(self, kind: str, wxid: str, value) -> dict:
        return {"text": self._client.send_text, "image": self._client.send_image, "file": self._client.send_file}[kind](wxid, value)

    # ---- 对外 ----
    def cancel(self, task_id) -> dict:
        """取消待执行的任务；已经开始发送的不能取消。"""
        with self._lock:
            t = self._store.get_task(task_id)
            if t is None:
                raise KeyError(task_id)
            if t["status"] != TASK_PENDING:
                raise ValueError("只有待执行的任务可以取消")
            now = self._clock()
            self._store.set_task_status(task_id, TASK_CANCELLED, finished_at=now)
            self._store.skip_remaining(task_id, "任务已取消，未发送", now)
            self._audit.log("schedule", task=task_id, event="cancelled")
            return self._store.get_task(task_id)


__all__ = ["Scheduler", "validate_task", "PARTS", "GRACE"]
