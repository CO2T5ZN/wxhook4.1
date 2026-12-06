# -*- coding: utf-8 -*-
"""tests/test_notify.py — 掉线判定、只通知一次、Webhook 报文与错误处理。进程查询和 HTTP 都用假的。"""
import os
import sys
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClock, captured_webhook as captured  # noqa: E402
from wxhook.automation import notify  # noqa: E402
from wxhook.automation.audit import AuditLog  # noqa: E402
from wxhook.automation.http import HttpError  # noqa: E402
from wxhook.automation.store import Store  # noqa: E402

WECOM = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc"
DINGTALK = "https://oapi.dingtalk.com/robot/send?access_token=xyz"


def _notifier(tmp_path, clock, *, pid=100, post=None, enabled=True, host="PC-01"):
    store = Store(str(tmp_path / "automation.db"), clock=clock)
    audit = AuditLog(str(tmp_path / "automation.jsonl"), clock=clock)
    state = SimpleNamespace(pid=pid)
    if enabled:
        store.update_app({"offline_notify": True, "channels": {"wecom": True}, "webhooks": {"wecom": WECOM}})
    n = notify.OfflineNotifier(store, audit, post=post, pid_of=lambda: state.pid, status_path=str(tmp_path / "gateway_status.txt"),
                               clock=clock, host=host)
    return n, store, audit, state


def _detach_line(path, reason="process-terminated", crash="null"):
    with open(path, "a", encoding="utf-8") as f:
        f.write("%s detached reason=%s crash=%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), reason, crash))


# ---- Webhook ----
def test_payload_and_success():
    assert notify.build_payload("wecom", "你好") == {"msgtype": "text", "text": {"content": "你好"}}
    assert notify.build_payload("dingtalk", "你好") == notify.build_payload("wecom", "你好")
    with pytest.raises(notify.NotifyError):
        notify.build_payload("sms", "你好")
    post = captured((200, {"errcode": 0, "errmsg": "ok"}))
    assert notify.send_webhook("wecom", WECOM, "微信已掉线", post=post) == {"errcode": 0, "errmsg": "ok"}
    url, payload, headers, _ = post.calls[0]
    assert url == WECOM and payload == {"msgtype": "text", "text": {"content": "微信已掉线"}}
    assert headers["Content-Type"] == "application/json"


@pytest.mark.parametrize("response, match", [
    ((400, {"errcode": 93000, "errmsg": "invalid webhook url"}), "93000"),
    ((503, "Service Unavailable"), "HTTP 503"),
])
def test_webhook_failures(response, match):
    with pytest.raises(notify.NotifyError, match=match):
        notify.send_webhook("dingtalk", DINGTALK, "x", post=captured(response))


def test_webhook_transport_error():
    def boom(url, payload, headers=None, timeout=10.0):
        raise HttpError("请求失败：ConnectError: dns failure")
    with pytest.raises(notify.NotifyError, match="ConnectError"):
        notify.send_webhook("wecom", WECOM, "x", post=boom)


def test_webhook_url_validation():
    assert notify.check_webhook_url("wecom", "  %s  " % WECOM) == WECOM
    assert notify.check_webhook_url("wecom", "") == ""                       # 留空：这个渠道不启用
    assert notify.check_webhook_url("dingtalk", None) == ""                  # 传 null 同样视为清空
    for channel, url in (("wecom", DINGTALK), ("dingtalk", WECOM), ("wecom", "ftp://x"), ("wecom", 123)):
        with pytest.raises(ValueError):
            notify.check_webhook_url(channel, url)


def test_offline_message_text():
    text = notify.offline_message("微信主进程已退出", 1_800_000_000, "PC-01")
    assert text.splitlines()[0] == "wxhook 提醒：微信已掉线"
    assert "原因：微信主进程已退出" in text and "主机：PC-01" in text and "请尽快重新登录" in text
    assert "主机" not in notify.offline_message("x", 1_800_000_000, "")


# ---- 掉线判定 ----
def test_offline_notified_once_per_outage(tmp_path):
    clock = FakeClock()
    n, _, audit, state = _notifier(tmp_path, clock)
    post = captured((200, {"errcode": 0}))
    n._post = post
    assert n.check() is None                                     # 在线
    state.pid = None
    clock.advance(5)
    event = n.check()
    assert event["reason"] == "微信主进程已退出" and event["notified"] == {"wecom": "ok"}
    assert "微信已掉线" in post.calls[0][1]["text"]["content"]
    for _ in range(5):                                           # 还在掉线：不再发
        clock.advance(5)
        assert n.check() is None
    assert len(post.calls) == 1
    assert [e["kind"] for e in audit.tail()] == ["offline", "notify"]

    state.pid = 100                                              # 恢复
    clock.advance(5)
    assert n.check() is None
    state.pid = None                                             # 又掉线，但距上次通知不到 60 秒：不再发
    clock.advance(5)
    assert n.check() is None
    for _ in range(30):                                          # 一直掉线：过了 60 秒也不会再发（还是同一次掉线）
        clock.advance(5)
        assert n.check() is None
    assert len(post.calls) == 1
    state.pid = 100                                              # 恢复后再掉线，才再通知
    clock.advance(5)
    assert n.check() is None
    state.pid = None
    clock.advance(5)
    assert n.check()["reason"] == "微信主进程已退出"
    assert len(post.calls) == 2


def test_started_offline_does_not_alert_but_later_outages_do(tmp_path):
    """服务启动时微信本来就没开不算掉线；之后来了又走才算。"""
    clock = FakeClock()
    n, _, _, state = _notifier(tmp_path, clock, pid=None)
    post = captured((200, {"errcode": 0}))
    n._post = post
    assert n.check() is None and post.calls == []
    state.pid = 100
    clock.advance(5)
    assert n.check() is None
    state.pid = None
    clock.advance(5)
    assert n.check()["notified"] == {"wecom": "ok"}               # 回归：启动时在线的话，第一次掉线不能漏


def test_detached_line_from_connector_counts_as_offline(tmp_path):
    clock = FakeClock()
    n, _, _, state = _notifier(tmp_path, clock)
    post = captured((200, {"errcode": 0}))
    n._post = post
    path = str(tmp_path / "gateway_status.txt")
    _detach_line(path, "application-requested")                  # 启动前已有的历史行
    assert n.check() is None
    _detach_line(path, "process-terminated", "crash.json")
    clock.advance(5)
    event = n.check()
    assert event["reason"].startswith("连接器报告：") and "process-terminated" in event["reason"]
    assert state.pid == 100                                      # 主进程还在（连接器自己断了），也算掉线
    with open(path, "a", encoding="utf-8") as f:                 # 没写完的半行不算
        f.write("2026-12-05 14:00:00 detached reason=pro")
    clock.advance(5)
    assert n.check() is None
    with open(path, "a", encoding="utf-8") as f:
        f.write("cess-terminated crash=null\n")
    clock.advance(120)
    assert "process-terminated" in n.check()["reason"]


def test_no_notification_when_switch_is_off(tmp_path):
    clock = FakeClock()
    n, _, audit, state = _notifier(tmp_path, clock, enabled=False)
    post = captured((200, {"errcode": 0}))
    n._post = post
    assert n.check() is None
    state.pid = None
    clock.advance(5)
    event = n.check()
    assert event["reason"] and event["notified"] == {} and post.calls == []     # 记流水账，不发
    assert all(e["kind"] != "notify" for e in audit.tail())


def test_pid_lookup_error_is_not_treated_as_offline(tmp_path):
    clock = FakeClock()
    n, _, _, _ = _notifier(tmp_path, clock)

    def boom():
        raise RuntimeError("wmi unavailable")
    n._pid_of = boom
    assert n.check() is None and n.offline_reason() is None      # 查不到进程状态不下结论，不误报


def test_each_channel_reports_its_own_result(tmp_path):
    clock = FakeClock()
    n, store, _, state = _notifier(tmp_path, clock)
    store.update_app({"channels": {"dingtalk": True}, "webhooks": {"dingtalk": DINGTALK}})
    replies = iter([(200, {"errcode": 0}), (400, {"errcode": 310000, "errmsg": "keywords not in content"})])

    def post(url, payload, headers=None, timeout=10.0):
        return next(replies)
    n._post = post
    assert n.check() is None                                     # 先在线
    state.pid = None
    clock.advance(5)
    assert n.check()["notified"] == {"wecom": "ok", "dingtalk": "接口返回错误 310000：keywords not in content"}


def test_send_test_uses_saved_url(tmp_path):
    clock = FakeClock()
    n, store, _, _ = _notifier(tmp_path, clock)
    post = captured((200, {"errcode": 0, "errmsg": "ok"}))
    n._post = post
    assert n.send_test("wecom") == {"errcode": 0, "errmsg": "ok"}
    assert post.calls[0][0] == WECOM and "测试消息" in post.calls[0][1]["text"]["content"]
    with pytest.raises(ValueError, match="钉钉"):
        n.send_test("dingtalk")                                  # 钉钉的地址没填
    with pytest.raises(ValueError, match="wecom"):
        n.send_test("sms")
    n._post = captured((400, {"errcode": 93000, "errmsg": "invalid webhook url"}))
    with pytest.raises(notify.NotifyError, match="93000"):
        n.send_test("wecom")
