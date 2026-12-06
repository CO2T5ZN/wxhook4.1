# -*- coding: utf-8 -*-
"""tests/test_api_automation.py — 自动化接口：参数校验与状态码、引擎由 lifespan 启停、跨来源白名单。
用 TestClient 直接调 wxhook.server.app，引擎换成临时目录里的假客户端引擎（不连微信、不写项目的 logs/）。"""
import os
import sys
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient  # noqa: E402

from fakes import FakeClient, FakeClock, captured, captured_webhook, until  # noqa: E402
from wxhook import api_automation, server  # noqa: E402
from wxhook import wxenv  # noqa: E402
from wxhook.automation import ai  # noqa: E402
from wxhook.automation.engine import Engine  # noqa: E402
from wxhook.automation.store import Store  # noqa: E402

WECOM = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc"
AI_OK = (200, {"choices": [{"message": {"content": "你好！"}}]})
AI_BODY = {"base_url": "https://api.openai.com/v1", "format": "openai", "model": "gpt-4o-mini", "api_key": "sk-test",
           "prompt": "你是助手"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    client = FakeClient()
    store = Store(str(tmp_path / "automation.db"))
    eng = Engine(client, store, logs_dir=str(tmp_path), pid_of=lambda: 100, ai_workers=0,
                 ai_post=captured(AI_OK), hook_post=captured_webhook((200, {"errcode": 0})), tick=0.01)
    monkeypatch.setattr(server, "get_engine", lambda: eng)
    return SimpleNamespace(http=TestClient(server.app), eng=eng, client=client, store=store, tmp=tmp_path)


def test_autoreply_settings_roundtrip(env):
    r = env.http.get("/api/autoreply/settings")
    assert r.status_code == 200 and r.json() == {"enabled": False, "scope": "all", "whitelist": [], "blacklist": [],
                                                 "keyword_enabled": True}
    r = env.http.put("/api/autoreply/settings", json={"enabled": True, "scope": "blacklist", "blacklist": ["room@chatroom"]})
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["scope"] == "blacklist"
    assert env.http.get("/api/autoreply/settings").json()["whitelist"] == []          # 没传的字段保持
    assert env.http.put("/api/autoreply/settings", json={"scope": "everyone"}).status_code == 422
    assert env.http.put("/api/autoreply/settings", json={"whitelist": "wxid_a"}).status_code == 422


def test_keywords_crud(env):
    http = env.http
    r = http.post("/api/autoreply/keywords", json={"keyword": "价格", "reply": "价目表已发送"})
    assert r.status_code == 200 and r.json()["keyword"] == {"id": 1, "keyword": "价格", "reply": "价目表已发送",
                                                            "created_at": r.json()["keyword"]["created_at"]}
    r = http.post("/api/autoreply/keywords", json={"keyword": "价格", "reply": "重复"})
    assert r.status_code == 400 and "已经存在" in r.json()["detail"]
    assert http.post("/api/autoreply/keywords", json={"keyword": " ", "reply": "x"}).status_code == 400
    assert http.put("/api/autoreply/keywords/1", json={"keyword": "地址", "reply": "科技园 3 栋"}).json()["keyword"]["keyword"] == "地址"
    assert http.put("/api/autoreply/keywords/9", json={"keyword": "a", "reply": "b"}).status_code == 404
    r = http.get("/api/autoreply/keywords")
    assert r.json()["count"] == 1 and r.json()["keywords"][0]["reply"] == "科技园 3 栋"
    assert http.delete("/api/autoreply/keywords/1").json() == {"ok": True, "deleted": True}
    assert http.delete("/api/autoreply/keywords/1").status_code == 404
    assert http.get("/api/autoreply/keywords").json()["count"] == 0


def test_ai_settings_and_test_connection(env):
    http = env.http
    assert http.put("/api/autoreply/ai", json={"enabled": True}).status_code == 400            # 还没配
    r = http.put("/api/autoreply/ai", json=AI_BODY)
    assert r.status_code == 200 and r.json()["api_key"] == "sk-test" and r.json()["enabled"] is False
    r = http.get("/api/autoreply/ai")
    assert r.json()["api_key"] == "sk-test" and r.json()["prompt"] == "你是助手"                # 本机请求能看到完整 Key
    assert http.put("/api/autoreply/ai", json={"enabled": True}).json()["enabled"] is True
    assert http.put("/api/autoreply/ai", json={"format": "grpc"}).status_code == 422
    r = http.post("/api/autoreply/ai/test")
    assert r.status_code == 200 and r.json() == {"ok": True, "reply": "你好！"}
    r = http.post("/api/autoreply/ai/test", json={**AI_BODY, "model": "另一个模型"})             # 用还没保存的配置测
    assert r.status_code == 200 and r.json()["reply"] == "你好！"
    assert env.eng._ai_post.calls[-1][1]["model"] == "另一个模型"
    assert env.http.get("/api/autoreply/ai").json()["model"] == "gpt-4o-mini"                  # 测试不改动已保存的设置
    env.eng._ai_post = captured((401, {"error": {"message": "Incorrect API key"}}))          # 接口用的是引擎里注入的 HTTP 函数
    r = http.post("/api/autoreply/ai/test")
    assert r.status_code == 502 and "401" in r.json()["detail"]


def test_ai_test_connection_retries_on_rate_limit(env, monkeypatch):
    """测试连接和正式回复共用同一套限流重试：429 之后每 3 秒一次；这里不让它真等。"""
    limited = (429, {"error": {"message": "该模型当前访问量过大"}})
    responses = iter([limited, limited, AI_OK])
    clock, sleeps = FakeClock(), []
    post = captured(lambda: next(responses))

    def sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds)
    monkeypatch.setattr(env.eng, "ai_client",
                        lambda cfg, **options: ai.AIClient(cfg, post=post, sleep=sleep, clock=clock, **options))
    env.http.put("/api/autoreply/ai", json=AI_BODY)
    r = env.http.post("/api/autoreply/ai/test")
    assert r.status_code == 200 and r.json() == {"ok": True, "reply": "你好！"}
    assert sleeps == [3.0, 3.0] and len(post.calls) == 3

    responses = iter([limited] * 100)                     # 一直限流：120 秒后按失败处理
    r = env.http.post("/api/autoreply/ai/test")
    assert r.status_code == 502 and "已重试 39 次" in r.json()["detail"] and "访问量过大" in r.json()["detail"]


def test_api_key_is_masked_for_remote_callers(env, monkeypatch):
    for host, expected in (("127.0.0.1", True), ("::1", True), ("testclient", True), ("192.168.1.9", False)):
        assert api_automation._is_local(SimpleNamespace(client=SimpleNamespace(host=host))) is expected
    assert api_automation._is_local(SimpleNamespace(client=None)) is False
    assert api_automation._mask("1234567") == "123***" and api_automation._mask("123") == "***"
    env.http.put("/api/autoreply/ai", json=AI_BODY)
    monkeypatch.setattr(api_automation, "_is_local", lambda request: False)                   # 模拟远程来源
    assert env.http.get("/api/autoreply/ai").json()["api_key"] == "sk-***"


def _task_body(**over):
    body = {"run_at": time.time() + 600, "text": "明早九点例会", "contacts": ["wxid_a", "room@chatroom"]}
    body.update(over)
    return body


def test_schedule_tasks(env):
    http, _ = env.http, env.eng
    img = env.tmp / "海报.png"
    img.write_bytes(b"\x89PNG")
    assert http.post("/api/schedule/tasks", json=_task_body(run_at=time.time() - 1)).status_code == 400   # 过去的时间
    assert "晚于现在" in http.post("/api/schedule/tasks", json=_task_body(run_at=0)).json()["detail"]
    assert http.post("/api/schedule/tasks", json=_task_body(text="   ")).status_code == 400               # 没有内容
    assert http.post("/api/schedule/tasks", json=_task_body(contacts=[])).status_code == 400
    assert "文件不存在" in http.post("/api/schedule/tasks", json=_task_body(file_path=str(env.tmp / "没有.docx"))).json()["detail"]
    r = http.post("/api/schedule/tasks", json=_task_body(image_path=str(img)))
    assert r.status_code == 200 and r.json()["ok"] is True
    task = r.json()["task"]
    assert task["status"] == "pending" and task["image"] == str(img)
    assert task["contacts"] == [{"wxid": "wxid_a", "name": "wxid_a"}, {"wxid": "room@chatroom", "name": "room@chatroom"}]
    assert task["counts"] == {"total": 2, "sent": 0, "failed": 0, "pending": 2}

    r = http.get("/api/schedule/tasks")
    assert r.json()["count"] == 1 and r.json()["tasks"][0]["id"] == task["id"]
    assert http.get("/api/schedule/tasks", params={"status": "pending"}).json()["count"] == 1
    assert http.get("/api/schedule/tasks", params={"status": "done"}).json()["tasks"] == []
    assert http.get("/api/schedule/tasks", params={"status": "whatever"}).status_code == 400
    r = http.get("/api/schedule/tasks/%d" % task["id"])
    assert [x["wxid"] for x in r.json()["results"]] == ["wxid_a", "room@chatroom"]
    assert r.json()["results"][0] == {"wxid": "wxid_a", "name": "wxid_a", "is_group": False, "state": "pending",
                                      "parts": [], "error": None, "done_at": None}
    assert http.get("/api/schedule/tasks/999").status_code == 404

    r = http.post("/api/schedule/tasks/%d/cancel" % task["id"])
    assert r.status_code == 200 and r.json()["task"]["status"] == "cancelled"
    assert all(x["error"] == "任务已取消，未发送" for x in http.get("/api/schedule/tasks/%d" % task["id"]).json()["results"])
    assert http.post("/api/schedule/tasks/%d/cancel" % task["id"]).status_code == 409                   # 已取消的不能再取消
    assert http.post("/api/schedule/tasks/999/cancel").status_code == 404


def test_task_uses_contact_display_names(env):
    env.client.contact_map = {"wxid_a": SimpleNamespace(display_name="客户王芳")}
    env.eng.names.refresh(force=True)
    task = env.http.post("/api/schedule/tasks", json=_task_body(contacts=["wxid_a", "wxid_unknown"])).json()["task"]
    assert [c["name"] for c in task["contacts"]] == ["客户王芳", "wxid_unknown"]


def test_recent_messages_and_log(env):
    http = env.http
    assert http.get("/api/messages/recent").json() == {"count": 0, "messages": []}
    env.store.update_autoreply({"enabled": True})
    env.store.add_keyword("价格", "价目表已发送")
    env.eng.on_event({"direction": "in", "username": "room@chatroom", "sender": "wxid_b", "kind": "text",
                      "text": "价格多少", "wall": "14:32:08", "svrid": "7"})
    env.eng.on_event({"direction": "out", "username": "wxid_a", "sender": "wxid_me", "kind": "voice", "wall": "14:32:09"})
    r = http.get("/api/messages/recent")
    rows = r.json()["messages"]
    assert r.json()["count"] == 2 and rows[0]["kind"] == "voice" and rows[1]["text"] == "价格多少"
    assert rows[1]["source"] == "group" and rows[0]["self"] is True
    assert http.get("/api/messages/recent", params={"source": "group"}).json()["count"] == 1
    assert http.get("/api/messages/recent", params={"source": "private"}).json()["count"] == 1
    assert http.get("/api/messages/recent", params={"limit": 1}).json()["count"] == 1
    assert http.get("/api/messages/recent", params={"limit": 0}).status_code == 422
    assert http.get("/api/messages/recent", params={"source": "allx"}).status_code == 422
    assert env.client.sent_pairs() == [("text", "room@chatroom")]                          # 消息进来自动回复了
    events = http.get("/api/automation/log").json()["events"]
    assert events[-1]["kind"] == "autoreply" and events[-1]["reply"] == "价目表已发送"


def test_app_settings_and_notify_test(env):
    http = env.http
    assert http.get("/api/settings").json()["auto_download"] is True
    r = http.put("/api/settings", json={"auto_download": False})
    assert r.status_code == 200 and r.json()["settings"]["auto_download"] is False
    assert env.eng._img_applied is None                                                      # 让引擎尽快把新值同步给网关
    assert http.put("/api/settings", json={"offline_notify": True, "channels": {"wecom": True}}).status_code == 400
    assert "Webhook" in http.put("/api/settings", json={"channels": {"wecom": True}}).json()["detail"]
    r = http.put("/api/settings", json={"offline_notify": True, "channels": {"wecom": True}, "webhooks": {"wecom": WECOM}})
    assert r.status_code == 200 and r.json()["settings"]["channels"] == {"wecom": True, "dingtalk": False}
    assert http.put("/api/settings", json={"channels": {"sms": True}}).status_code == 400
    assert http.put("/api/settings", json={"webhooks": {"dingtalk": WECOM}}).status_code == 400     # 填反了

    r = http.post("/api/settings/notify/test", json={"channel": "wecom"})
    assert r.status_code == 200 and r.json()["response"] == {"errcode": 0}
    assert "测试消息" in env.eng.notifier._post.calls[-1][1]["text"]["content"]
    assert http.post("/api/settings/notify/test", json={"channel": "dingtalk"}).status_code == 400          # 钉钉地址没填
    assert http.post("/api/settings/notify/test", json={"channel": "sms"}).status_code == 422
    url = "https://oapi.dingtalk.com/robot/send?access_token=t"
    assert http.post("/api/settings/notify/test", json={"channel": "dingtalk", "url": url}).status_code == 200   # 先测再保存
    assert env.eng.notifier._post.calls[-1][0] == url
    assert http.post("/api/settings/notify/test", json={"channel": "dingtalk", "url": WECOM}).status_code == 400
    env.eng.notifier._post = captured_webhook((400, {"errcode": 310000, "errmsg": "keywords not in content"}))
    r = http.post("/api/settings/notify/test", json={"channel": "wecom"})
    assert r.status_code == 502 and "钉钉" not in r.json()["detail"] and "310000" in r.json()["detail"]


def test_status_has_new_fields(env):
    r = env.http.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert set(body) >= {"db_keys_verified", "queue", "automation", "weixin_pid", "self_wxid", "dll_version"}
    assert body["automation"] is False and body["queue"] is None                              # 引擎 / 队列还没建


def test_lifespan_starts_and_stops_engine(tmp_path, monkeypatch):
    client = FakeClient()
    eng = Engine(client, Store(str(tmp_path / "automation.db")), logs_dir=str(tmp_path), pid_of=lambda: 100,
                 ai_workers=0, tick=0.01)
    def fake_get_engine():                                       # 与真实的 get_engine 一致：登记到模块变量并启动
        server._engine = eng
        eng.start()
        return eng
    monkeypatch.setattr(server, "get_engine", fake_get_engine)
    monkeypatch.setattr(server, "_engine", None)
    assert not eng.running
    try:
        with TestClient(server.app) as http:
            assert until(lambda: eng.running)
            assert http.get("/api/settings").status_code == 200
        assert not eng.running                                                                   # 服务关停时引擎跟着停
    finally:
        client.stop_events()


def test_server_still_serves_when_engine_cannot_start(tmp_path, monkeypatch):
    def broken():
        raise wxenv.StorageError("找不到微信数据目录，请设置环境变量 WXHOOK_STORAGE")
    monkeypatch.setattr(server, "get_engine", broken)
    with TestClient(server.app) as http:                                                         # 引擎起不来不挡服务启动
        assert http.get("/api/status").status_code == 200
        assert http.get("/docs").status_code == 200
        r = http.get("/api/autoreply/settings")
        assert r.status_code == 503 and "WXHOOK_STORAGE" in r.json()["error"]


def test_cors_allows_only_configured_origins(env):
    http = env.http
    preflight = {"Access-Control-Request-Method": "PUT", "Access-Control-Request-Headers": "content-type"}
    r = http.options("/api/autoreply/settings", headers={"Origin": "http://localhost:5173", **preflight})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "http://localhost:5173"
    r = http.get("/api/settings", headers={"Origin": "app://wxhook"})
    assert r.headers["access-control-allow-origin"] == "app://wxhook"
    r = http.options("/api/autoreply/settings", headers={"Origin": "https://evil.example", **preflight})
    assert r.status_code == 400 and "access-control-allow-origin" not in r.headers
    assert http.post("/api/schedule/tasks", json={}).status_code == 422                           # 不是允许的来源：预检都过不了


def test_cors_origins_can_be_extended_with_env(monkeypatch):
    monkeypatch.setattr(server, "get_engine", lambda: None)
    assert server.cors_origins() == ["http://localhost:5173", "app://wxhook"]
    monkeypatch.setenv("WXHOOK_CORS_ORIGINS", "http://192.168.1.5:5173, ")
    assert server.cors_origins() == ["http://localhost:5173", "app://wxhook", "http://192.168.1.5:5173"]
