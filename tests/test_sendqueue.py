# -*- coding: utf-8 -*-
"""tests/test_sendqueue.py — 发送队列的限速逻辑与状态机。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wxhook.sendqueue import SendQueue, next_delay  # noqa: E402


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
