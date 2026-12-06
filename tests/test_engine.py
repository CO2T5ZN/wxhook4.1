# -*- coding: utf-8 -*-
"""tests/test_engine.py — 引擎把各模块跑在后台线程里：事件流 → 自动回复 + 最近消息；定时线程驱动定时任务、掉线检测、设置同步。"""
import os
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClient, captured_webhook, until  # noqa: E402
from wxhook.automation.engine import Engine  # noqa: E402
from wxhook.automation.store import Store  # noqa: E402
from wxhook.client import GatewayError  # noqa: E402

WECOM = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc"


def _engine(tmp_path, client=None, **kw):
    client = client or FakeClient()
    state = SimpleNamespace(pid=100)
    store = Store(str(tmp_path / "automation.db"))
    eng = Engine(client, store, logs_dir=str(tmp_path), pid_of=lambda: state.pid, ai_workers=0, tick=0.01, **kw)
    return SimpleNamespace(eng=eng, client=client, store=store, state=state, logs=tmp_path)


def _in(text, chat="wxid_a", sender="wxid_b"):
    return {"direction": "in", "username": chat, "sender": sender, "kind": "text", "text": text, "wall": "10:00:00"}


def test_events_are_replied_and_buffered(tmp_path):
    t = _engine(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    t.eng.start()
    try:
        assert until(lambda: t.eng.running and t.eng.scheduler is not None)
        t.client.push(_in("价格多少"))
        assert until(lambda: len(t.client.sent) == 1)
        t.client.push({"direction": "out", "username": "wxid_a", "sender": "wxid_me", "kind": "text", "text": "收到"})
        assert until(lambda: len(t.eng.recent) == 2)
    finally:
        t.eng.stop()
        t.client.stop_events()
    assert t.client.sent[0]["value"] == "价目表已发送" and t.client.sent[0]["to"] == "wxid_a"
    assert t.client.iter_calls == [(True, True)]                      # 只跟随启动之后的新消息，不回放旧消息
    rows = t.eng.recent.list(name=t.eng.names.name)
    assert [r["text"] for r in rows] == ["收到", "价格多少"] and rows[1]["sender"] == "wxid_b"
    assert not t.eng.running


def test_events_after_stop_are_not_processed(tmp_path):
    t = _engine(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    t.eng.start()
    assert until(lambda: len(t.client.iter_calls) == 1)
    t.eng.stop()
    t.client.push(_in("价格多少"))                                     # 停下之后才到的消息
    t.client.stop_events()
    time.sleep(0.1)
    assert t.client.sent == [] and len(t.eng.recent) == 0


def test_event_stream_error_is_retried(tmp_path):
    t = _engine(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    t.client.iter_error = RuntimeError("events file busy")
    t.eng.start()
    try:
        assert until(lambda: len(t.client.iter_calls) >= 2)          # 读失败后重新跟随
        t.client.push(_in("价格多少"))
        assert until(lambda: len(t.client.sent) == 1)
    finally:
        t.eng.stop()
        t.client.stop_events()


def test_ticker_runs_scheduler_and_offline_check(tmp_path):
    t = _engine(tmp_path, hook_post=captured_webhook((200, {"errcode": 0})))
    t.store.update_app({"offline_notify": True, "channels": {"wecom": True}, "webhooks": {"wecom": WECOM}})
    task = t.store.create_task(time.time() - 1, "到点了", "", "", [{"wxid": "wxid_a", "name": "wxid_a"}])
    t.eng.start()
    try:
        assert until(lambda: t.store.get_task(task["id"])["status"] == "done")
        assert t.client.sent_pairs() == [("text", "wxid_a")]
        time.sleep(0.15)                                              # 在线状态下不该有掉线记录
        assert [e["kind"] for e in t.eng.audit.tail() if e["kind"] == "offline"] == []
        t.state.pid = None
        assert until(lambda: any(e["kind"] == "notify" for e in t.eng.audit.tail()))
    finally:
        t.eng.stop()
        t.client.stop_events()
    assert [e["kind"] for e in t.eng.audit.tail()].count("offline") == 1


def test_image_setting_is_synced_and_retried(tmp_path):
    t = _engine(tmp_path)
    t.store.update_app({"auto_download": False})
    t.eng.start()
    try:
        assert until(lambda: t.eng._img_applied == 0) and t.client.image_calls[-1] == 0
        calls = len(t.client.image_calls)
        time.sleep(0.1)
        assert len(t.client.image_calls) == calls                    # 同步过就不再反复下发

        t.client.image_error = GatewayError("gateway timeout")        # 网关没连上：改了设置同步不过去
        t.store.update_app({"auto_download": True})
        t.eng.invalidate_image_config()
        assert until(lambda: len(t.client.image_calls) > calls + 2)
        assert t.eng._img_applied is None                            # 新设置还没同步成功：保持"未同步"
        t.client.image_error = None
        assert until(lambda: t.eng._img_applied == 1) and t.client.image_calls[-1] == 1
    finally:
        t.eng.stop()
        t.client.stop_events()


def test_names_are_refreshed_by_ticker(tmp_path):
    t = _engine(tmp_path)
    t.client.contact_map = {"wxid_a": SimpleNamespace(display_name="王芳"), "wxid_b": SimpleNamespace(display_name="张伟")}
    t.eng.start()
    try:
        t.client.push(_in("在吗"))
        assert until(lambda: t.eng.names.name("wxid_a") == "王芳" and len(t.eng.recent) == 1)
    finally:
        t.eng.stop()
        t.client.stop_events()
    row = t.eng.recent.list(name=t.eng.names.name)[0]
    assert row["chat"] == "王芳" and row["sender"] == "张伟"


def test_start_stop_are_idempotent_and_threads_are_named(tmp_path):
    t = _engine(tmp_path)
    t.eng.start()
    t.eng.start()
    try:
        assert [th.name for th in t.eng._threads] == ["wxhook-automation-events", "wxhook-automation-tick"]
        assert all(th.daemon for th in t.eng._threads)               # 守护线程：不挡进程退出
    finally:
        t.eng.stop()
        t.eng.stop()
        t.client.stop_events()
    assert t.eng._threads == []


def test_ticker_survives_component_errors(tmp_path):
    t = _engine(tmp_path)
    boom = RuntimeError("database is locked")
    ticks = []

    def bad_tick():
        ticks.append(1)
        raise boom
    t.eng.scheduler.tick = bad_tick
    t.eng.notifier.check = bad_tick
    t.eng.start()
    try:
        assert until(lambda: len(ticks) >= 4)                        # 出错不退出，下一轮照常
        assert all(th.is_alive() for th in t.eng._threads if th.name.endswith("-tick"))
    finally:
        t.eng.stop()
        t.client.stop_events()


def test_engine_logs_component_errors_without_raising(tmp_path, capsys):
    t = _engine(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    t.client.fail_enqueue = GatewayError("gateway timeout")
    t.eng.on_event(_in("价格"))                                       # 入队失败：不抛，流水账里有记录
    t.eng.recent.add(_in("x"))
    t.eng.autoreply.handle = lambda msg: (_ for _ in ()).throw(RuntimeError("bug in rules"))
    t.eng.on_event(_in("价格"))                                       # 规则处理崩了：消息照样进缓冲
    out = capsys.readouterr().err
    assert "自动回复处理出错" in out and len(t.eng.recent) == 3
