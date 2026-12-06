# -*- coding: utf-8 -*-
"""tests/test_hook_message.py — hook 上报的原始消息 → 解析后的事件（GatewayClient.parse_hook_message）。

重点是会话 ID 和方向。2026-12-05 实测（107 条收到的消息）：同步到的消息里 MessageInfo +0x18(from) 是发消息的一方、
+0x38(to) 是收消息的一方——别人发来的 from 才是会话（群 ID 或对方 wxid），to 是自己。
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClient  # noqa: E402
from wxhook.automation.audit import AuditLog  # noqa: E402
from wxhook.automation.autoreply import AutoReply  # noqa: E402
from wxhook.automation.recent import RecentMessages, to_row  # noqa: E402
from wxhook.automation.store import Store  # noqa: E402
from wxhook.client import GatewayClient  # noqa: E402

SELF = "wxid_me"
ROOM = "12345678901@chatroom"


def parse(self_wxid=SELF, **raw):
    """raw 是 hook 上报的字段（readOutgoing / readIncoming 读到的那些）。parse_hook_message 只用到 self_wxid。"""
    client = GatewayClient.__new__(GatewayClient)
    client.self_wxid = self_wxid
    return client.parse_hook_message(raw)


def test_incoming_group_message_belongs_to_the_room():
    d = parse(**{"dir": "in", "from": ROOM, "to": SELF, "sender": "wxid_a"}, content="wxid_a:\n大家好", type=1)
    assert d["username"] == ROOM and d["is_group"] is True
    assert d["sender"] == "wxid_a" and d["text"] == "大家好" and d["direction"] == "in"


def test_incoming_private_message_belongs_to_the_peer():
    # 私聊的"实际发言人"字段可能是空的，也可能和 from 相同
    for sender in ("", "wxid_friend"):
        d = parse(**{"dir": "in", "from": "wxid_friend", "to": SELF, "sender": sender}, content="在吗", type=1)
        assert d["username"] == "wxid_friend" and d["is_group"] is False
        assert d["sender"] == "wxid_friend" and d["direction"] == "in"
    # 企业微信联系人也一样：会话是对方
    d = parse(**{"dir": "in", "from": "111@openim", "to": SELF}, content="收到", type=1)
    assert d["username"] == "111@openim" and d["is_group"] is False


def test_own_message_synced_from_another_device_counts_as_outgoing():
    d = parse(**{"dir": "in", "from": SELF, "to": "wxid_friend", "sender": SELF}, content="我到啦", type=1)
    assert d["direction"] == "out" and d["username"] == "wxid_friend" and d["sender"] == SELF and d["is_group"] is False
    d = parse(**{"dir": "in", "from": ROOM, "to": SELF, "sender": SELF}, content=SELF + ":\n收到", type=1)
    assert d["direction"] == "out" and d["username"] == ROOM and d["is_group"] is True and d["sender"] == SELF


def test_outgoing_message_keeps_the_talker():
    d = parse(**{"dir": "out", "talker": "wxid_friend", "from": SELF, "to": "wxid_friend"}, content="好", type=1)
    assert d["username"] == "wxid_friend" and d["direction"] == "out"
    d = parse(**{"dir": "out", "talker": ROOM}, content="@wxid_a 开会", type=1, atlist="wxid_a")
    assert d["username"] == ROOM and d["is_group"] is True


def test_without_self_wxid_the_conversation_still_falls_back_to_from():
    d = parse(self_wxid="", **{"dir": "in", "from": ROOM, "to": "wxid_me", "sender": "wxid_a"}, content="wxid_a:\nhi", type=1)
    assert d["username"] == ROOM and d["is_group"] is True and d["direction"] == "in"
    d = parse(self_wxid="", **{"dir": "in", "from": "wxid_friend", "to": "wxid_me"}, content="在吗", type=1)
    assert d["username"] == "wxid_friend" and d["is_group"] is False


def test_autoreply_does_not_answer_messages_sent_by_the_user(tmp_path):
    """自己在手机上发的消息同步过来：会话是对方，但按发出方向处理，不能触发自动回复。"""
    store = Store(str(tmp_path / "automation.db"))
    client = FakeClient()
    reply = AutoReply(store, client, recent=RecentMessages(), names=SimpleNamespace(name=lambda wxid: ""),
                      audit=AuditLog(str(tmp_path / "automation.jsonl")), workers=0)
    store.update_autoreply({"enabled": True, "scope": "all"})
    store.add_keyword("价格", "价目表已发送")
    synced = parse(**{"dir": "in", "from": SELF, "to": "wxid_friend", "sender": SELF}, content="价格多少", type=1)
    assert reply.handle(synced) == "ignored" and client.sent == []


def test_panel_rows_show_the_conversation_of_each_message():
    names = {ROOM: "产品交流群", "wxid_friend": "王芳", "wxid_me": "我"}
    group = parse(**{"dir": "in", "from": ROOM, "to": SELF, "sender": "wxid_friend"}, content="wxid_friend:\n大家好", type=1)
    private = parse(**{"dir": "in", "from": "wxid_friend", "to": SELF}, content="在吗", type=1)
    synced = parse(**{"dir": "in", "from": SELF, "to": "wxid_friend", "sender": SELF}, content="我到啦", type=1)
    row = to_row(group, names.get)
    assert (row["source"], row["chat"], row["chat_id"], row["sender"], row["self"]) == ("group", "产品交流群", ROOM, "王芳", False)
    row = to_row(private, names.get)
    assert (row["source"], row["chat"], row["sender"], row["self"]) == ("private", "王芳", "王芳", False)
    row = to_row(synced, names.get)
    assert (row["source"], row["chat"], row["sender"], row["self"]) == ("private", "王芳", "我", True)
