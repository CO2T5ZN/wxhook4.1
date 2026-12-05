# -*- coding: utf-8 -*-
"""tests/test_sendqueue.py — 发送队列的限速逻辑、状态机与 SQLite 持久化。"""
import os
import pathlib
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from wxhook.sendqueue import QueueLeaseError, SendQueue, _QueueStore, next_delay  # noqa: E402


def test_next_delay_ranges():
    """同会话 1~2 秒、跨会话 3~4 秒。"""
    for _ in range(50):
        d = next_delay("chatA", "chatA")
        assert 1.0 <= d <= 2.0
    for _ in range(50):
        d = next_delay("chatA", "chatB")
        assert 3.0 <= d <= 4.0
    assert 3.0 <= next_delay(None, "chatB") <= 4.0


class FakeClock:
    """手动推进的单调时钟；sleep 直接推进时钟并记录每次等待时长。"""

    def __init__(self):
        self.now = 1000.0
        self.waits = []

    def clock(self):
        return self.now

    def sleep(self, d):
        self.waits.append(d)
        self.now += d


def _mkqueue(clock):
    sent = []
    q = SendQueue(lambda kind, args: sent.append((kind, args["to"])),
                  clock=clock.clock, sleep=clock.sleep)
    return q, sent


def _wait_done(q, n, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        snap = q.snapshot()
        if len(snap["done"]) >= n and not snap["queued"] and not snap["running"]:
            return snap
        time.sleep(0.01)
    raise AssertionError("queue did not finish in time: %r" % (q.snapshot(),))


def test_queue_spacing():
    """A、A、B 三条：第一条立即发，第二条等 1~2 秒，第三条（跨会话）等 3~4 秒。"""
    clock = FakeClock()
    q, sent = _mkqueue(clock)
    q.start()
    r1 = q.enqueue("text", {"to": "chatA", "text": "1"})
    r2 = q.enqueue("text", {"to": "chatA", "text": "2"})
    r3 = q.enqueue("text", {"to": "chatB", "text": "3"})
    assert len({r1["id"], r2["id"], r3["id"]}) == 3   # ID 唯一；position 是竞争快照，只要求合理
    assert {r1["position"], r2["position"], r3["position"]} <= {1, 2, 3}
    snap = _wait_done(q, 3)
    assert [x[1] for x in sent] == ["chatA", "chatA", "chatB"]
    assert len(clock.waits) == 2                      # 第一条不等待
    assert 1.0 <= clock.waits[0] <= 2.0               # 同会话
    assert 3.0 <= clock.waits[1] <= 4.0               # 跨会话
    states = {x["id"]: x["state"] for x in snap["done"]}
    assert all(states[i] == "sent" for i in (r1["id"], r2["id"], r3["id"]))
    q.stop()


def test_queue_failure_keeps_spacing():
    """某条失败不影响后续，也不重置限速（下一条仍按间隔等待）。"""
    clock = FakeClock()
    calls = []

    def flaky(kind, args):
        calls.append(args["to"])
        if len(calls) == 1:
            raise RuntimeError("boom")

    q = SendQueue(flaky, clock=clock.clock, sleep=clock.sleep)
    q.start()
    q.enqueue("text", {"to": "chatA", "text": "1"})
    q.enqueue("text", {"to": "chatA", "text": "2"})
    snap = _wait_done(q, 2)
    by_id = {x["id"]: x for x in snap["done"]}
    states = [x["state"] for x in snap["done"]]
    assert "failed" in states and "sent" in states
    assert len(clock.waits) == 1 and 1.0 <= clock.waits[0] <= 2.0
    item = [x for x in snap["done"] if x["state"] == "failed"][0]
    assert "boom" in (by_id[item["id"]]["error"] or "")
    q.stop()


# ---- 持久化（SQLite 镜像）----

def _mkstore_queue(path):
    sent = []
    q = SendQueue(lambda kind, args: sent.append((kind, args["to"])), store_path=path)
    return q, sent


def test_store_roundtrip(tmp_path):
    """enqueue 实时落盘 → 新队列实例 restore() 恢复 queued 条目并继续 id 序号。"""
    db = str(tmp_path / "q.db")
    q1, _ = _mkstore_queue(db)
    q1.enqueue("text", {"to": "filehelper", "text": "a"})
    q1.enqueue("text", {"to": "wxid_x", "text": "b"})
    del q1

    q2, _ = _mkstore_queue(db)
    assert q2.restore() == 2
    assert [x["id"] for x in q2.snapshot()["queued"]] == ["s000001", "s000002"]
    q2.enqueue("text", {"to": "filehelper", "text": "c"})   # 计数器已对齐，不撞 id
    assert q2.get("s000003")["state"] == "queued"


def test_restore_skips_done_and_fails_running(tmp_path):
    """sent 条目不恢复；running 条目（上次进程在发送途中退出）结果未知：标 failed，不自动重发。"""
    db = str(tmp_path / "q.db")
    q1, _ = _mkstore_queue(db)
    a = q1.enqueue("text", {"to": "f", "text": "a"})["id"]
    b = q1.enqueue("text", {"to": "f", "text": "b"})["id"]
    c = q1.enqueue("text", {"to": "g", "text": "c"})["id"]
    store = _QueueStore(db)
    store.update_state(a, "sent", done_at=1.0)        # 上次进程已发出
    store.update_state(b, "running", started_at=2.0)  # 上次进程退出时正发到这条
    del q1

    q2, sent = _mkstore_queue(db)
    assert q2.restore() == 1                          # 只有 queued 的 c 回到队列
    assert [x["id"] for x in q2.snapshot()["queued"]] == [c]
    it = q2.get(b)
    assert it["state"] == "failed" and it["error"].startswith("interrupted")   # 不自动重发，原因写在 error 里
    assert q2.get(a)["state"] == "sent"               # 重启前的历史条目仍能按 id 查到
    assert [r["id"] for r in store.load_pending()] == [c]   # b（running）已在库中标 failed，待处理的只剩还在排队的 c
    q2.start()
    snap = _wait_done(q2, 1)
    q2.stop()
    assert sent == [("text", "g")]                    # a、b 都没有再发一遍
    assert [x["id"] for x in snap["done"]] == [b, c]  # b 以 failed 留在最近结果里，重启后一眼能看到
    assert store.load_pending() == []


def test_dispatch_persists_states(tmp_path):
    """派发中的状态变化实时落盘：发完的是 sent 且结果能回读，失败的带 error，args 原样保存。"""
    db = str(tmp_path / "q.db")
    clock = FakeClock()

    def send(kind, args):
        if args["to"] == "bad":
            raise RuntimeError("boom")
        return {"ok": 1}

    q = SendQueue(send, clock=clock.clock, sleep=clock.sleep, store_path=db)
    q.start()
    q.enqueue("text", {"to": "good", "text": "a"})
    q.enqueue("quote", {"to": "bad", "text": "b", "refer": {"svrid": "1", "sender": "x"}})
    q.enqueue("file", {"to": "good", "path": "D:/x.pdf", "name": None})
    _wait_done(q, 3)
    q.stop()
    store = _QueueStore(db)
    rows = {i: store.get(i) for i in ("s000001", "s000002", "s000003")}
    assert [rows[i]["state"] for i in rows] == ["sent", "failed", "sent"]
    assert rows["s000001"]["result"] == {"ok": 1} and rows["s000001"]["done_at"] is not None
    assert "boom" in rows["s000002"]["error"]
    assert rows["s000003"]["args"] == {"to": "good", "path": "D:/x.pdf", "name": None}
    assert store.load_pending() == []
    assert SendQueue(send).restore() == 0              # 没开持久化的队列：restore 是空操作


# ---- 真实进程：强杀恢复 / 单进程独占 ----

def _child_env():
    env = dict(os.environ)
    env["PYTHONPATH"] = ROOT + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def _run_child(code, *args):
    return subprocess.run([sys.executable, "-c", code, *args], env=_child_env(),
                          capture_output=True, timeout=30)


def _kill_tree(p):
    """结束子进程及其子孙。venv 的 python.exe 是跳板，真实解释器是它的子进程：只杀 p 本身会漏掉持锁的那个。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    else:
        p.kill()
    p.wait()


def test_hard_kill_recovery(tmp_path):
    """进程在发送途中被强杀（os._exit）：新进程接管队列库后，没发的继续发，发到一半的标 failed。"""
    db, sent = str(tmp_path / "q.db"), str(tmp_path / "sent.txt")
    # 子进程：a 发完、b 发送途中被强杀、c 还在排队（间隔设 0 让三条连着发）
    child = """
import os, pathlib, sys, time
from wxhook.sendqueue import SendQueue
db, sent = sys.argv[1], sys.argv[2]

def send(kind, args):
    if args["to"] == "b":
        os._exit(1)
    pathlib.Path(sent).write_text(args["to"])

q = SendQueue(send, store_path=db, same=(0, 0), cross=(0, 0))
for to in "abc":
    q.enqueue("text", {"to": to, "text": to})
q.start()
time.sleep(60)
"""
    r = _run_child(child, db, sent)
    assert r.returncode == 1, r.stderr.decode("utf-8", "replace")
    assert pathlib.Path(sent).read_text() == "a"

    got = []
    q = SendQueue(lambda kind, args: got.append(args["to"]), store_path=db)
    assert q.restore() == 1
    it = q.get("s000002")
    assert it["state"] == "failed" and it["error"].startswith("interrupted")
    q.start()
    snap = _wait_done(q, 1)
    q.stop()
    assert got == ["c"]
    assert [x["id"] for x in snap["done"]] == ["s000002", "s000003"]


def test_store_is_single_process(tmp_path):
    """队列库同一时间只能被一个进程持有：别的进程占着时打开抛 QueueLeaseError，持有者被强杀后自动释放。"""
    db, ready = str(tmp_path / "q.db"), str(tmp_path / "held")
    child = """
import pathlib, sys, time
from wxhook.sendqueue import _QueueStore
_QueueStore(sys.argv[1])
pathlib.Path(sys.argv[2]).touch()
time.sleep(60)
"""
    p = subprocess.Popen([sys.executable, "-c", child, db, ready], env=_child_env(),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 20
        while not os.path.exists(ready) and time.time() < deadline:
            time.sleep(0.05)
        assert os.path.exists(ready), "子进程没有及时拿到队列库"
        with pytest.raises(QueueLeaseError):
            _QueueStore(db)
    finally:
        _kill_tree(p)
    _QueueStore(db)      # 持有者被强杀后系统自动释放，新进程立刻能接管
