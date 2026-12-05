# -*- coding: utf-8 -*-
"""wxhook.sendqueue — 发送队列与全局限速器。

发消息不直接调用微信，而是进入一个全局 FIFO 队列，由单个派发线程按限速规则逐条发送：

- 单会话（与上一条同会话）：间隔随机 1~2 秒
- 跨会话（与上一条不同会话）：间隔随机 3~4 秒
- 间隔从上一条**发送完成**的时刻起算；服务刚启动的第一条立即发送

限速器是全局共享的（所有会话、所有接口调用共用一个队列），保证任意时刻只有一条消息在发送。

持久化（store_path，常驻的 server 进程启用）：条目和状态变化实时镜像到 SQLite（WAL），进程重启后
restore() 把上次没发完的条目接回来。内存结构不变，派发线程照旧只读内存，数据库只做重启恢复的底稿。
"""
from __future__ import annotations

import itertools
import json
import os
import random
import sqlite3
import sys
import threading
import time

_rng = random.SystemRandom()   # 限速抖动也走系统级随机源
from typing import Callable

_SCHEMA = ("CREATE TABLE IF NOT EXISTS send_queue (id TEXT PRIMARY KEY, kind TEXT NOT NULL, "
           "args_json TEXT NOT NULL, to_wxid TEXT, state TEXT NOT NULL, enqueued_at REAL, started_at REAL, "
           "done_at REAL, result_json TEXT, error TEXT)")
_INTERRUPTED = "interrupted: 上次服务在发送途中退出，这条消息是否已发出未知；为避免重复没有自动重发，需要的话请重新入队"

_leases: dict[str, object] = {}       # 本进程已持有的队列库独占锁（规范路径 → 锁文件句柄）
_leases_guard = threading.Lock()


class QueueLeaseError(RuntimeError):
    """队列库正被另一个进程使用。"""


def _acquire_lease(path: str) -> None:
    """独占队列库：本进程重复打开直接复用；被别的进程占着抛 QueueLeaseError。

    用锁文件 <库>.lock 上 1 字节的区间锁（Windows LockFile / POSIX flock）——持有者退出时系统自动释放，
    服务重启后新进程立刻能接管，不会留下残锁。
    """
    key = os.path.normcase(os.path.abspath(path))
    with _leases_guard:
        if key in _leases:
            return
        f = open(key + ".lock", "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            f.close()
            raise QueueLeaseError("发送队列库正被另一个进程使用（%s.lock 被占用）：同一时间只能有一个服务持有发送队列，"
                                  "多半是上一个服务进程没退干净，按端口查 PID 结束它再试" % key) from e
        _leases[key] = f


def _dumps(v):
    return None if v is None else json.dumps(v, ensure_ascii=False)


def _item_from_row(row) -> dict:
    """数据库行 → 内存条目（与 enqueue 建的字典同构）。"""
    args = json.loads(row["args_json"])
    result = row["result_json"]
    return {"id": row["id"], "kind": row["kind"], "args": args, "state": row["state"], "to": args.get("to"),
            "result": None if result is None else json.loads(result), "error": row["error"],
            "enqueued_at": row["enqueued_at"], "started_at": row["started_at"], "done_at": row["done_at"]}


class _QueueStore:
    """队列的 SQLite 镜像（server 用 logs/send_queue.db）。WAL 模式：条目一入队就落盘，进程被强杀也不丢。"""

    def __init__(self, path: str):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        _acquire_lease(path)
        self._lock = threading.Lock()
        # isolation_level=None：每条语句自动提交。连接跨线程使用，访问统一走 self._lock
        self._conn = sqlite3.connect(path, timeout=1.0, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute(_SCHEMA)

    def insert(self, item: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO send_queue (id, kind, args_json, to_wxid, state, enqueued_at, started_at, done_at, "
                "result_json, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                # default=str 只是兜底：HTTP 来的 args 本来就是 JSON，不让记账的序列化问题挡住发送
                (item["id"], item["kind"], json.dumps(item["args"], ensure_ascii=False, default=str), item["to"],
                 item["state"], item["enqueued_at"], item["started_at"], item["done_at"],
                 _dumps(item["result"]), item["error"]))

    def update_state(self, iid: str, state: str, started_at=None, done_at=None, result=None, error=None) -> None:
        """整体覆盖一条的状态字段（内存条目里这几个字段总是成套更新）。"""
        with self._lock:
            self._conn.execute("UPDATE send_queue SET state = ?, started_at = ?, done_at = ?, result_json = ?, "
                               "error = ? WHERE id = ?",
                               (state, started_at, done_at, _dumps(result), error, iid))

    def get(self, iid: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM send_queue WHERE id = ?", (iid,)).fetchone()
        return _item_from_row(row) if row else None

    def load_pending(self) -> list[dict]:
        """上次进程没走完的条目（queued 排队中 / running 发送途中退出），按入队顺序。"""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM send_queue WHERE state IN ('queued', 'running') "
                                      "ORDER BY CAST(substr(id, 2) AS INTEGER)").fetchall()
        return [_item_from_row(r) for r in rows]

    def max_seq(self) -> int:
        """库里最大的流水号（id 去掉前缀 s），空库为 0。"""
        with self._lock:
            row = self._conn.execute("SELECT MAX(CAST(substr(id, 2) AS INTEGER)) FROM send_queue").fetchone()
        return int(row[0] or 0)


def next_delay(prev_chat: str | None, chat: str,
               same: tuple[float, float] = (1.0, 2.0),
               cross: tuple[float, float] = (3.0, 4.0)) -> float:
    """与上一条消息之间的间隔：同会话 1~2 秒随机，跨会话 3~4 秒随机。"""
    return _rng.uniform(*same) if prev_chat == chat else _rng.uniform(*cross)


class SendQueue:
    """全局发送队列。send_fn(kind, args) 执行实际发送，抛异常视为该条失败。

    store_path：给了就把条目镜像到这个 SQLite 库（见 _QueueStore）并支持 restore()；不给则纯内存
    （短命进程、测试用）。
    """

    def __init__(self, send_fn: Callable,
                 same: tuple[float, float] = (1.0, 2.0), cross: tuple[float, float] = (3.0, 4.0),
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 store_path: str | None = None):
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
        self._store = _QueueStore(store_path) if store_path else None

    # ---- 对外接口 ----
    def enqueue(self, kind: str, args: dict) -> dict:
        """入队并立即返回 {"id", "position"}。args 里必须带 to（用于限速）。

        开了持久化时先落盘再进内存：落盘失败整条抛给调用方（这条消息没被接受），不会出现"收下了却没记上"。
        """
        with self._cv:
            iid = "s%06d" % next(self._counter)
            item = {"id": iid, "kind": kind, "args": dict(args), "state": "queued",
                    "to": args.get("to"), "result": None, "error": None,
                    "enqueued_at": time.time(), "started_at": None, "done_at": None}
            if self._store is not None:
                self._store.insert(item)
            self._items[iid] = item
            self._order.append(iid)
            position = sum(1 for x in self._order if self._items[x]["state"] == "queued")
            self._cv.notify()
        return {"id": iid, "position": position}

    def get(self, iid: str) -> dict | None:
        with self._lock:
            item = self._items.get(iid)
            if item is not None:
                return dict(item)
        return self._store.get(iid) if self._store is not None else None   # 重启前的条目：内存里没有，查镜像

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

    def restore(self) -> int:
        """接回上次进程留下的条目，返回重新排队的条数；须在 start() 之前调用（没开持久化时是空操作）。

        - queued：按原顺序载回队列，派发线程启动后接着发；
        - running：上次退出时正发到一半，结果未知。不自动重发（消息可能已经发出，重发就是重复），
          标成 failed 并写明原因，要不要重发由调用方决定。
        """
        if self._store is None:
            return 0
        with self._lock:
            rows = self._store.load_pending()
            for row in rows:
                if row["state"] == "running":
                    row.update(state="failed", done_at=time.time(), error=_INTERRUPTED)
                    self._store.update_state(row["id"], "failed", started_at=row["started_at"],
                                             done_at=row["done_at"], error=_INTERRUPTED)
                self._items[row["id"]] = row
                self._order.append(row["id"])
            self._counter = itertools.count(self._store.max_seq() + 1)   # 流水号接着上次的走，不撞主键
            return sum(1 for r in rows if r["state"] == "queued")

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
                self._persist(item)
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
                self._persist(item)

    def _persist(self, item: dict) -> None:
        """状态变化写镜像。写失败只记日志：消息已经发出去了，不能因为记不上账把派发线程搞挂。"""
        if self._store is None:
            return
        try:
            self._store.update_state(item["id"], item["state"], started_at=item["started_at"], done_at=item["done_at"],
                                     result=item["result"], error=item["error"])
        except sqlite3.Error as e:
            print("[sendqueue] 队列库写入失败（%s: %s），条目 %s 的 %s 状态没有落盘"
                  % (type(e).__name__, e, item["id"], item["state"]), file=sys.stderr, flush=True)
