# -*- coding: utf-8 -*-
"""tests/test_scheduler.py — 定时任务：创建校验、到点按 文本 → 图片 → 文件 分别入队、失败处理、取消、补发、重启续发。"""
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClock, FakeClient  # noqa: E402
from wxhook.automation.audit import AuditLog  # noqa: E402
from wxhook.automation.scheduler import GRACE, Scheduler, validate_task  # noqa: E402
from wxhook.automation.store import Store  # noqa: E402
from wxhook.client import GatewayError  # noqa: E402


def _setup(tmp_path, **kw):
    clock = FakeClock()
    client = FakeClient()
    store = Store(str(tmp_path / "automation.db"), clock=clock)
    audit = AuditLog(str(tmp_path / "automation.jsonl"), clock=clock)
    sched = Scheduler(store, client, audit, clock=clock, **kw)
    return SimpleNamespace(sched=sched, store=store, client=client, audit=audit, clock=clock)


def _task(t, contacts=("wxid_a", "wxid_b"), text="明天九点例会", image="", file="", in_sec=60):
    return t.store.create_task(t.clock() + in_sec, text, image, file, [{"wxid": w, "name": w} for w in contacts])


def _kinds(t):
    return [(s["to"][-1], s["kind"]) for s in t.client.sent]          # wxid_a → a，wxid_b → b


# ---- 创建校验 ----
def test_validate_task_normalizes_and_rejects(tmp_path):
    img, doc = str(tmp_path / "图.png"), str(tmp_path / "说明.docx")
    for p in (img, doc):
        open(p, "wb").close()
    now = 1_800_000_000.0
    out = validate_task(now + 60, "  通知  ", " %s " % img, doc, [" wxid_a ", "wxid_b", "wxid_a", "", None], now=now)
    assert out == (now + 60.0, "通知", img, doc, ["wxid_a", "wxid_b"])
    with pytest.raises(ValueError, match="晚于现在"):
        validate_task(now, "通知", "", "", ["wxid_a"], now=now)
    with pytest.raises(ValueError, match="格式不对"):
        validate_task("明天", "通知", "", "", ["wxid_a"], now=now)
    with pytest.raises(ValueError, match="至少填写"):
        validate_task(now + 60, "   ", "", "", ["wxid_a"], now=now)
    with pytest.raises(ValueError, match="至少一个联系人"):
        validate_task(now + 60, "通知", "", "", [], now=now)
    with pytest.raises(ValueError, match="图片文件不存在"):
        validate_task(now + 60, "", str(tmp_path / "没有.png"), "", ["wxid_a"], now=now)
    with pytest.raises(ValueError, match="文件不存在"):
        validate_task(now + 60, "", "", str(tmp_path / "没有.docx"), ["wxid_a"], now=now)


# ---- 到点发送 ----
def test_sends_text_image_file_separately_for_each_contact(tmp_path):
    img, doc = str(tmp_path / "海报.png"), str(tmp_path / "通知.docx")
    for p in (img, doc):
        open(p, "wb").close()
    t = _setup(tmp_path)
    task = _task(t, image=img, file=doc)
    assert t.sched.tick() == 0 and t.client.sent == []                 # 还没到点
    t.clock.advance(61)
    assert t.sched.tick() == 1
    for _ in range(6):
        t.sched.tick()
    assert _kinds(t) == [("a", "text"), ("a", "image"), ("a", "file"),
                         ("b", "text"), ("b", "image"), ("b", "file")]
    assert [s["value"] for s in t.client.sent[:3]] == ["明天九点例会", img, doc]
    done = t.store.get_task(task["id"])
    assert done["status"] == "done" and done["started_at"] == t.clock() and done["finished_at"] == t.clock()
    assert done["counts"] == {"total": 2, "sent": 2, "failed": 0, "pending": 0}
    results = t.store.list_results(task["id"])
    assert all(r["state"] == "sent" for r in results)
    assert [(p["kind"], p["state"], p["id"]) for p in results[1]["parts"]] == [
        ("text", "sent", "s000004"), ("image", "sent", "s000005"), ("file", "sent", "s000006")]
    assert t.sched.tick() == 0 and len(t.client.sent) == 6             # 完成后不再动
    assert [e["event"] for e in t.audit.tail()] == ["start", "sent", "sent", "done"]


def test_waits_for_queue_result_before_next_part(tmp_path):
    t = _setup(tmp_path)
    t.client.outcomes.extend(["queued"])
    task = _task(t, contacts=("wxid_a",), text="只有文本")
    t.clock.advance(61)
    t.sched.tick()
    t.sched.tick()
    assert len(t.client.sent) == 1 and t.store.get_result(task["id"], "wxid_a")["state"] == "sending"
    t.client.finish("s000001", "sent")
    t.sched.tick()
    assert t.store.get_task(task["id"])["status"] == "done"


def test_failure_stops_that_contact_and_moves_on(tmp_path):
    """一个联系人的某一条失败了：他后面的内容不再发，下一个联系人照常。"""
    img = str(tmp_path / "海报.png")
    open(img, "wb").close()
    t = _setup(tmp_path)
    t.client.outcomes.extend(["sent", "failed"])                        # wxid_a 的图片失败
    task = _task(t, image=img)
    t.clock.advance(61)
    for _ in range(5):
        t.sched.tick()
    assert _kinds(t) == [("a", "text"), ("a", "image"), ("b", "text"), ("b", "image")]
    a = t.store.get_result(task["id"], "wxid_a")
    assert a["state"] == "failed" and a["error"] == "发送失败：GatewayError: 网关没连上"
    assert [(p["kind"], p["state"]) for p in a["parts"]] == [("text", "sent"), ("image", "failed")]
    assert t.store.get_task(task["id"])["counts"] == {"total": 2, "sent": 1, "failed": 1, "pending": 0}


def test_enqueue_error_is_contained(tmp_path):
    t = _setup(tmp_path)
    task = _task(t, contacts=("wxid_a", "wxid_b"))
    t.clock.advance(61)
    t.client.fail_once = GatewayError("gateway timeout")
    t.sched.tick()                                                     # 开始执行；第一个联系人入队失败，第二个照常
    assert t.store.get_result(task["id"], "wxid_a")["error"] == "入队失败：GatewayError: gateway timeout"
    t.sched.tick()
    assert t.store.get_result(task["id"], "wxid_b")["state"] == "sent" and t.store.get_task(task["id"])["status"] == "done"


def test_missing_file_aborts_the_whole_task(tmp_path):
    """到点时图片文件已经不在了：一个联系人都不发，原因写在任务和每个联系人上。"""
    t = _setup(tmp_path)
    task = _task(t, image=str(tmp_path / "被删掉了.png"), file=str(tmp_path / "也没了.docx"))
    t.clock.advance(61)
    t.sched.tick()
    got = t.store.get_task(task["id"])
    assert got["status"] == "failed" and "图片文件不存在" in got["note"] and t.client.sent == []
    results = t.store.list_results(task["id"])
    assert all(r["state"] == "skipped" and r["error"] == got["note"] for r in results)


def test_missed_task_runs_within_grace_and_expires_after(tmp_path):
    t = _setup(tmp_path, grace=GRACE)
    late = _task(t, contacts=("wxid_a",), in_sec=-3600)                  # 服务晚开了一小时
    t.sched.tick()                                                     # 开始执行并入队
    t.sched.tick()                                                     # 看到发送结果，任务结束
    assert t.store.get_task(late["id"])["status"] == "done" and len(t.client.sent) == 1
    old = _task(t, contacts=("wxid_b",), in_sec=-GRACE - 5)              # 错过了超过 24 小时
    t.sched.tick()
    got = t.store.get_task(old["id"])
    assert got["status"] == "failed" and "没有补发" in got["note"]
    assert t.store.get_result(old["id"], "wxid_b")["state"] == "skipped" and len(t.client.sent) == 1


def test_cancel_pending_task(tmp_path):
    t = _setup(tmp_path)
    task = _task(t)
    out = t.sched.cancel(task["id"])
    assert out["status"] == "cancelled"
    assert all(r["state"] == "skipped" and r["error"] == "任务已取消，未发送" for r in t.store.list_results(task["id"]))
    t.clock.advance(61)
    assert t.sched.tick() == 0 and t.client.sent == []                   # 取消后到点也不发
    with pytest.raises(ValueError, match="待执行"):
        t.sched.cancel(task["id"])
    with pytest.raises(KeyError):
        t.sched.cancel(999)


def test_running_task_cannot_be_cancelled(tmp_path):
    t = _setup(tmp_path)
    t.client.outcomes.extend(["queued"])
    task = _task(t, contacts=("wxid_a",))
    t.clock.advance(61)
    t.sched.tick()
    with pytest.raises(ValueError, match="待执行"):
        t.sched.cancel(task["id"])                                     # 已经开始发送：不能取消
    assert t.store.get_task(task["id"])["status"] == "running"


def test_two_due_tasks_start_together(tmp_path):
    t = _setup(tmp_path)
    _task(t, contacts=("wxid_a",))
    _task(t, contacts=("wxid_b",))
    t.clock.advance(61)
    assert t.sched.tick() == 2
    assert _kinds(t) == [("a", "text"), ("b", "text")]


# ---- 重启续发 ----
def test_recovers_running_tasks_after_restart(tmp_path):
    t = _setup(tmp_path)
    t.client.outcomes.extend(["queued", "queued"])
    task = _task(t, contacts=("wxid_a", "wxid_b"))
    t.clock.advance(61)
    t.sched.tick()
    t.sched.tick()                                                     # wxid_a 的那条在排队，任务停在执行中
    assert len(t.client.sent) == 1

    restarted = Scheduler(t.store, t.client, t.audit, clock=t.clock)     # 服务重启：按库里的进度接着发
    assert restarted.recover() == [task["id"]]
    restarted.tick()
    assert len(t.client.sent) == 1                                     # 那条还在排队：等
    t.client.finish("s000001", "sent")
    restarted.tick()                                                   # 发完了 → 下一个联系人
    assert _kinds(t) == [("a", "text"), ("b", "text")]
    t.client.finish("s000002", "sent")
    restarted.tick()
    assert t.store.get_task(task["id"])["status"] == "done"


def test_recovered_in_flight_message_counts_as_failed_not_resent(tmp_path):
    """重启时正发到一半的那条会被发送队列标成失败：这个联系人按失败处理，不会重复发。"""
    t = _setup(tmp_path)
    task = _task(t, contacts=("wxid_a", "wxid_b"))
    t.clock.advance(61)
    t.sched.tick()
    t.client.finish("s000001", "failed", "interrupted: 上次服务在发送途中退出")
    restarted = Scheduler(t.store, t.client, t.audit, clock=t.clock)
    restarted.tick()
    assert _kinds(t) == [("a", "text"), ("b", "text")]       # 没有给 wxid_a 再发一次
    assert "interrupted" in t.store.get_result(task["id"], "wxid_a")["error"]
