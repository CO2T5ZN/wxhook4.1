# -*- coding: utf-8 -*-
"""tests/test_autoreply.py — 自动回复的判定：范围与名单、关键词优先、冷却、AI 分支、出错不外抛。全部用假客户端。"""
import os
import sys
import threading
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClock, FakeClient, captured, until  # noqa: E402
from wxhook.automation.ai import AIClient  # noqa: E402
from wxhook.automation.autoreply import COOLDOWN, AutoReply, in_scope  # noqa: E402
from wxhook.automation.audit import AuditLog  # noqa: E402
from wxhook.automation.recent import RecentMessages  # noqa: E402
from wxhook.automation.store import Store  # noqa: E402
from wxhook.client import GatewayError  # noqa: E402

NAMES = {"wxid_b": "张伟"}
ROOM = "room@chatroom"
AI_CFG = {"enabled": True, "base_url": "https://api.openai.com/v1", "format": "openai", "model": "gpt-4o-mini",
          "api_key": "sk-test", "prompt": "你是助手"}


def _setup(tmp_path, ai_post=None, **kw):
    clock = FakeClock()
    client = FakeClient()
    store = Store(str(tmp_path / "automation.db"), clock=clock)
    audit = AuditLog(str(tmp_path / "automation.jsonl"), clock=clock)
    recent = RecentMessages(clock=clock)
    reply = AutoReply(store, client, recent=recent, names=SimpleNamespace(name=NAMES.get), audit=audit,
                      clock=clock, ai_post=ai_post, workers=0, **kw)
    return SimpleNamespace(reply=reply, store=store, client=client, recent=recent, audit=audit, clock=clock)


def _in(text, chat="wxid_a", sender="wxid_b", kind="text", **kw):
    return {"direction": "in", "username": chat, "sender": sender, "kind": kind, "text": text, **kw}


@pytest.mark.parametrize("scope, lists, chat, expected", [
    ("all", {}, "wxid_a", True), ("all", {}, ROOM, True),
    ("group", {}, ROOM, True), ("group", {}, "wxid_a", False),
    ("whitelist", {"whitelist": ["wxid_a", ROOM]}, "wxid_a", True),
    ("whitelist", {"whitelist": ["wxid_a", ROOM]}, ROOM, True),
    ("whitelist", {"whitelist": ["wxid_a"]}, "wxid_b", False),
    ("blacklist", {"blacklist": [ROOM]}, ROOM, False), ("blacklist", {"blacklist": [ROOM]}, "wxid_a", True),
    ("nonsense", {}, "wxid_a", False),
])
def test_in_scope_matrix(scope, lists, chat, expected):
    assert in_scope(scope, chat, lists.get("whitelist", ()), lists.get("blacklist", ())) is expected


def test_master_switch_off_stops_everything(tmp_path):
    t = _setup(tmp_path)
    t.store.add_keyword("价格", "价目表已发送")
    t.store.update_ai(AI_CFG)
    assert t.reply.handle(_in("价格多少")) == "disabled"
    assert t.client.sent == []


def test_only_inbound_text_messages_trigger(tmp_path):
    t = _setup(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    for msg in (_in("价格多少", direction="out"),                                   # 本机发出的
                _in("价格多少", kind="system"), _in("价格多少", kind="revoke"),       # 系统和撤回
                _in("价格多少", kind="image"), _in("价格多少", kind="voice"),         # 没有正文可匹配的
                _in("   "), _in("价格多少", username="")):                           # 空正文、没有会话
        assert t.reply.handle(msg) == "ignored"
    assert t.client.sent == []
    assert t.reply.handle(_in("好的，价格发我", kind="quote")) == "keyword"           # 引用回复的正文也算文本


def test_keyword_reply_earliest_rule_wins(tmp_path):
    t = _setup(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    t.store.add_keyword("多少", "另一条规则")
    assert t.reply.handle(_in("请问价格多少？")) == "keyword"
    assert t.client.sent_pairs() == [("text", "wxid_a")] and t.client.sent[0]["value"] == "价目表已发送"
    events = t.audit.tail()
    assert events[-1]["kind"] == "autoreply" and events[-1]["rule"] == "keyword" and events[-1]["queue_id"] == "s000001"
    assert events[-1]["incoming"] == "请问价格多少？" and events[-1]["reply"] == "价目表已发送"
    t.clock.advance(COOLDOWN)
    assert t.reply.handle(_in("多少号发货", chat="wxid_c")) == "keyword"
    assert t.client.sent[-1]["value"] == "另一条规则"


def test_keyword_match_ignores_case_and_whitespace(tmp_path):
    t = _setup(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("Hello", "你好！")
    t.store.add_keyword("  发票  ", "发票请发到邮箱")
    assert t.reply.handle(_in("HELLO, anyone there?")) == "keyword"
    t.clock.advance(COOLDOWN)
    assert t.reply.handle(_in("  要开发票  ")) == "keyword"
    assert [s["value"] for s in t.client.sent] == ["你好！", "发票请发到邮箱"]


def test_scope_applies_to_keyword_and_ai(tmp_path):
    t = _setup(tmp_path, ai_post=captured((200, {"choices": [{"message": {"content": "自动回复"}}]})))
    t.store.update_autoreply({"enabled": True, "scope": "whitelist", "whitelist": [ROOM]})
    t.store.add_keyword("价格", "价目表已发送")
    assert t.reply.handle(_in("价格多少")) == "out_of_scope"
    assert t.reply.handle(_in("价格多少", chat=ROOM)) == "keyword"
    t.clock.advance(COOLDOWN)
    assert t.reply.handle(_in("在吗", chat="wxid_z")) == "out_of_scope"
    assert len(t.client.sent) == 1


def test_cooldown_is_per_chat(tmp_path):
    t = _setup(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    assert t.reply.handle(_in("价格")) == "keyword"
    assert t.reply.handle(_in("价格呢")) == "cooldown"              # 同一会话 3 秒内不重复回复
    assert t.reply.handle(_in("价格", chat="wxid_c")) == "keyword"  # 别的会话不受影响
    t.clock.advance(COOLDOWN - 0.01)
    assert t.reply.handle(_in("价格")) == "cooldown"
    t.clock.advance(0.02)
    assert t.reply.handle(_in("价格")) == "keyword"
    assert len(t.client.sent) == 3


def test_keyword_hit_wins_over_ai(tmp_path):
    post = captured((200, {"choices": [{"message": {"content": "AI 的回复"}}]}))
    t = _setup(tmp_path, ai_post=post)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    t.store.update_ai(AI_CFG)
    assert t.reply.handle(_in("价格多少")) == "keyword"
    assert post.calls == [] and t.client.sent[0]["value"] == "价目表已发送"
    t.clock.advance(COOLDOWN)
    assert t.reply.handle(_in("明天上班吗")) == "ai"                # 没命中关键词才交给 AI
    assert len(post.calls) == 1 and t.client.sent[1]["value"] == "AI 的回复"


def test_ai_reply_carries_recent_context(tmp_path):
    post = captured((200, {"choices": [{"message": {"content": "在的，请讲。"}}]}))
    t = _setup(tmp_path, ai_post=post)
    t.store.update_autoreply({"enabled": True})
    t.store.update_ai(AI_CFG)
    t.recent.add(_in("上次说的方案", chat="wxid_a"))
    t.recent.add({"direction": "out", "username": "wxid_a", "sender": "wxid_me", "kind": "text", "text": "明天给你"})
    t.recent.add(_in("另一个会话的消息", chat="wxid_z"))
    assert t.reply.handle(_in("在吗")) == "ai"
    url, body, headers, _ = post.calls[0]
    assert url.endswith("/chat/completions") and headers == {"Authorization": "Bearer sk-test"}
    assert body["messages"] == [{"role": "system", "content": "你是助手"},
                                {"role": "user", "content": "上次说的方案"},
                                {"role": "assistant", "content": "明天给你"},
                                {"role": "user", "content": "在吗"}]     # 触发消息放在上下文之后
    assert t.client.sent[0]["value"] == "在的，请讲。" and t.client.sent[0]["to"] == "wxid_a"
    assert t.audit.tail()[-1]["rule"] == "ai"


def test_ai_context_names_the_speaker_in_groups(tmp_path):
    post = captured((200, {"choices": [{"message": {"content": "好的"}}]}))
    t = _setup(tmp_path, ai_post=post)
    t.store.update_autoreply({"enabled": True})
    t.store.update_ai(AI_CFG)
    t.reply.handle(_in("价格多少", chat=ROOM))                       # 引擎在 handle 之后才把消息放进缓冲
    t.recent.add(_in("价格多少", chat=ROOM))
    t.clock.advance(COOLDOWN)
    assert t.reply.handle(_in("几点上班", chat=ROOM)) == "ai"
    assert [m["content"] for m in post.calls[-1][1]["messages"][1:]] == ["张伟: 价格多少", "张伟: 几点上班"]


@pytest.mark.parametrize("response, status", [
    ((401, {"error": {"message": "Incorrect API key"}}), "error"),
    ((200, {"choices": [{"message": {"content": "  "}}]}), "empty"),
    ((200, {"choices": []}), "empty"),
])
def test_ai_failure_sends_nothing(tmp_path, response, status):
    t = _setup(tmp_path, ai_post=captured(response))
    t.store.update_autoreply({"enabled": True})
    t.store.update_ai(AI_CFG)
    assert t.reply.handle(_in("在吗")) == "ai"
    assert t.client.sent == []
    assert t.audit.tail()[-1]["status"] == status


def test_ai_not_configured_is_reported_not_raised(tmp_path):
    t = _setup(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store._put("ai", {"enabled": True, "base_url": "", "model": "", "api_key": "", "format": "openai", "prompt": ""})   # 绕过校验造出没配好的状态
    assert t.reply.handle(_in("在吗")) == "ai"
    assert t.client.sent == [] and "API Base URL" in t.audit.tail()[-1]["error"]


def test_nothing_enabled_returns_no_rule(tmp_path):
    t = _setup(tmp_path)
    t.store.update_autoreply({"enabled": True, "keyword_enabled": False})
    assert t.reply.handle(_in("在吗")) == "no_rule"
    assert t.client.sent == []


def test_send_failure_is_audited_not_raised(tmp_path):
    t = _setup(tmp_path)
    t.store.update_autoreply({"enabled": True})
    t.store.add_keyword("价格", "价目表已发送")
    t.client.fail_enqueue = GatewayError("gateway timeout: is the gateway process running and attached?")
    assert t.reply.handle(_in("价格")) == "error"
    last = t.audit.tail()[-1]
    assert last["status"] == "error" and "gateway timeout" in last["error"]
    t.client.fail_enqueue = None
    assert t.reply.handle(_in("价格")) == "keyword"                  # 失败不占用冷却，下一条照常回复


def test_worker_mode_and_ai_busy(tmp_path):
    """AI 放到工作线程里做：handle 立即返回；同一会话生成期间来的新消息不再触发。"""
    clock = FakeClock()
    client = FakeClient()
    store = Store(str(tmp_path / "automation.db"), clock=clock)
    audit = AuditLog(str(tmp_path / "automation.jsonl"), clock=clock)
    gate, entered = threading.Event(), threading.Event()
    calls = []

    def post(url, body, headers, timeout):                # 参数顺序同 post_json：请求体在前、请求头在后
        calls.append(body)
        if len(calls) == 1:                    # 第一个请求卡住，模拟模型响应慢
            entered.set()
            gate.wait(5)
        return 200, {"choices": [{"message": {"content": "稍后回复你"}}]}
    reply = AutoReply(store, client, recent=RecentMessages(clock=clock), names=SimpleNamespace(name=lambda w: ""),
                      audit=audit, clock=clock, ai_post=post, workers=2)
    store.update_autoreply({"enabled": True})
    store.update_ai(AI_CFG)
    reply.start()
    try:
        assert reply.handle(_in("在吗")) == "ai"
        assert until(entered.is_set)
        assert reply.handle(_in("还在吗")) == "ai_busy"              # 上一个还在生成
        assert reply.handle(_in("在吗", chat="wxid_c")) == "ai"      # 别的会话照常
        assert until(lambda: len(client.sent) == 1)                 # wxid_c 的先回来
        gate.set()
        assert until(lambda: len(client.sent) == 2)
    finally:
        gate.set()
        reply.stop()
    reply.stop()                                                    # 重复停止无副作用
    assert sorted(s["to"] for s in client.sent) == ["wxid_a", "wxid_c"]
    assert all(s["value"] == "稍后回复你" for s in client.sent)


# ---- AI 接口限流（429）时的重试 ----

LIMITED = (429, {"error": {"message": "该模型当前访问量过大"}})


def _ai_setup(tmp_path, responses, hook=None, on_sleep=None):
    """带假时钟的 AI 自动回复（同步模式）。responses 依次是每次请求的返回；
    hook(第几次请求) 在每次请求之后被调用，on_sleep() 在每次等待重试之后被调用——用来模拟"等待期间设置变了 / 服务要停了"。"""
    clock = FakeClock()
    client = FakeClient()
    store = Store(str(tmp_path / "automation.db"), clock=clock)
    audit = AuditLog(str(tmp_path / "automation.jsonl"), clock=clock)
    pending = iter(responses)
    sleeps = []

    def post(url, body, headers, timeout):                 # 参数顺序同 post_json：请求体在前、请求头在后
        status, data = next(pending)
        post.calls.append((status, timeout))
        if hook:
            hook(len(post.calls))
        return status, data
    post.calls = []

    def sleep(seconds):                     # 不真等，只把时钟拨过去
        sleeps.append(seconds)
        clock.advance(seconds)
        if on_sleep:
            on_sleep()
    reply = AutoReply(store, client, recent=RecentMessages(clock=clock), names=SimpleNamespace(name=lambda w: ""),
                      audit=audit, clock=clock, workers=0,
                      ai_client=lambda cfg, **options: AIClient(cfg, post=post, sleep=sleep, clock=clock, **options))
    store.update_autoreply({"enabled": True})
    store.update_ai(AI_CFG)
    return SimpleNamespace(reply=reply, store=store, client=client, audit=audit, clock=clock, post=post, sleeps=sleeps)


def test_ai_reply_retries_on_rate_limit_and_records_it(tmp_path):
    t = _ai_setup(tmp_path, [LIMITED, LIMITED, (200, {"choices": [{"message": {"content": "在的，请讲。"}}]})])
    assert t.reply.handle(_in("在吗")) == "ai"
    assert t.sleeps == [3.0, 3.0] and len(t.post.calls) == 3
    assert t.client.sent[0]["value"] == "在的，请讲。" and t.client.sent[0]["to"] == "wxid_a"
    assert t.audit.tail()[-1]["status"] == "queued" and t.audit.tail()[-1]["retries"] == 2     # 流水账里记下重试了几次


def test_ai_reply_is_dropped_if_turned_off_while_waiting_for_a_retry(tmp_path):
    """等限流重试的一两分钟里，用户把 AI 回复关了：回复不再发出，流水账记 skipped。"""
    t = None

    def turn_off(index):
        if index == 1:                       # 第一次请求回了 429，等待期间用户关掉了 AI 回复
            t.store.update_ai({"enabled": False})
    t = _ai_setup(tmp_path, [LIMITED, (200, {"choices": [{"message": {"content": "不该发出去"}}]})], hook=turn_off)
    assert t.reply.handle(_in("在吗")) == "ai"
    assert t.client.sent == [] and t.sleeps == [3.0]
    last = t.audit.tail()[-1]
    assert last["status"] == "skipped" and last["rule"] == "ai" and last["retries"] == 1

    t = None

    def narrow(index):                       # 等待期间回复范围改成不含这个会话
        if index == 1:
            t.store.update_autoreply({"scope": "whitelist", "whitelist": ["wxid_other"]})
    t = _ai_setup(tmp_path, [LIMITED, (200, {"choices": [{"message": {"content": "不该发出去"}}]})], hook=narrow)
    assert t.reply.handle(_in("在吗")) == "ai" and t.client.sent == []
    assert t.audit.tail()[-1]["status"] == "skipped"


def test_ai_reply_is_dropped_when_service_stops_during_retry(tmp_path):
    t = _ai_setup(tmp_path, [LIMITED, (200, {"choices": [{"message": {"content": "不该发出去"}}]})],
                  on_sleep=lambda: t.reply._stopping.set())       # 等待重试的这 3 秒里服务被要求停止
    assert t.reply.handle(_in("在吗")) == "ai"
    assert t.client.sent == [] and len(t.post.calls) == 1          # 停止之后没有再请求，也没有发
    last = t.audit.tail()[-1]
    assert last["status"] == "error" and "已停止重试" in last["error"]


def test_ai_reply_gives_up_after_the_budget(tmp_path):
    t = _ai_setup(tmp_path, [LIMITED] * 200)
    assert t.reply.handle(_in("在吗")) == "ai"                      # 任务已经受理；结果看流水账
    assert t.client.sent == [] and len(t.post.calls) == 40
    last = t.audit.tail()[-1]
    assert last["status"] == "error" and "已重试 39 次" in last["error"]
