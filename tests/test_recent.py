# -*- coding: utf-8 -*-
"""tests/test_recent.py — 最近消息缓冲与面板展示字段：每种消息类型给什么、排序、来源筛选、AI 上下文、显示名解析。"""
import os
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClock, FakeClient  # noqa: E402
from wxhook.automation.recent import NameResolver, RecentMessages, image_url, to_row  # noqa: E402

NAMES = {"wxid_a": "王芳", "room@chatroom": "产品交流群", "wxid_z": "张伟", "wxid_me": "我"}
name = NAMES.get


def _msg(**kw):
    base = {"direction": "in", "username": "wxid_a", "sender": "wxid_a", "kind": "text", "text": "你好", "wall": "14:32:08", "svrid": "100"}
    base.update(kw)
    return base


def test_text_row():
    row = to_row(_msg(text="今晚八点开会"), name)
    assert row == {"time": "14:32:08", "chat": "王芳", "chat_id": "wxid_a", "source": "private", "sender": "王芳",
                   "sender_id": "wxid_a", "self": False, "kind": "text", "text": "今晚八点开会", "summary": None,
                   "desc": None, "file_name": None, "image": None, "svrid": "100"}
    row = to_row(_msg(direction="out", sender="wxid_me", text="收到", wall="", create_time=1_800_000_000), name)
    assert row["self"] is True and row["sender"] == "我"
    assert row["time"] == time.strftime("%H:%M:%S", time.localtime(1_800_000_000))    # 没有 wall 就用消息时间
    assert to_row(_msg(wall="", create_time="bad"), name)["time"] == ""               # 时间字段坏了也不崩


def test_unknown_names_fall_back_to_wxid():
    row = to_row(_msg(username="wxid_unknown", sender="wxid_unknown"), name)
    assert row["chat"] == "wxid_unknown" and row["sender"] == "wxid_unknown"
    row = to_row(_msg(username="wxid_unknown", kind="system", text="对方开启了朋友验证", sender=""), lambda w: "")
    assert row["sender"] == "wxid_unknown" and row["summary"] == "对方开启了朋友验证"     # 系统消息没有发言人：显示会话


def test_image_row():
    row = to_row(_msg(kind="image", text="", image={"width": 1600, "height": 1200}), name)
    assert row["image"] == {"url": "/api/image?to=wxid_a&svrid=100&variant=best", "width": 1600, "height": 1200}
    assert row["text"] == "" and row["summary"] is None and row["file_name"] is None
    assert image_url("room@chatroom@x", "5") == "/api/image?to=room%40chatroom%40x&svrid=5&variant=best"


def test_outgoing_image_has_no_url_until_server_id_exists():
    """本机刚发出的图片还没有服务器 ID：给不了缩略图地址，客户端显示占位。"""
    row = to_row(_msg(direction="out", kind="image", svrid="0", image={"width": 10, "height": 10}), name)
    assert row["image"]["url"] is None and row["image"]["width"] == 10
    assert image_url("wxid_a", "") is None


def test_file_row_shows_file_name_only():
    row = to_row(_msg(kind="file", text="需求规格说明书_v3.2.pdf", file={"name": "需求规格说明书_v3.2.pdf", "size": 1024}), name)
    assert row["file_name"] == "需求规格说明书_v3.2.pdf" and row["text"] == "" and row["summary"] is None
    row = to_row(_msg(kind="file", text="", file=None, file_name="手册.docx"), name)      # 发送路径上的文件：字段还没解析出来
    assert row["file_name"] == "手册.docx"
    assert to_row(_msg(kind="file", text="", file={}), name)["file_name"] == "文件"


def test_voice_row_has_only_the_kind():
    row = to_row(_msg(kind="voice"), name)
    assert row["kind"] == "voice" and row["text"] == "" and row["summary"] is None and row["image"] is None


def test_summaries_for_link_miniprogram_quote_system():
    row = to_row(_msg(kind="link", text="Flutter 3.44 正式发布",
                      link={"title": "Flutter 3.44 正式发布", "description": "新增桌面端窗口管理", "url": "https://flutter.dev"}), name)
    assert row["summary"] == "Flutter 3.44 正式发布" and row["desc"] == "新增桌面端窗口管理"
    row = to_row(_msg(kind="link", text="", link={"title": "", "description": "", "url": "https://x.dev"}), name)
    assert row["summary"] is None and row["desc"] == "https://x.dev"
    row = to_row(_msg(kind="miniprogram", text="腾讯文档", link={"title": "腾讯文档 · 项目排期表", "description": ""}), name)
    assert row["summary"] == "腾讯文档 · 项目排期表" and row["desc"] is None
    row = to_row(_msg(username="room@chatroom", sender="wxid_z", kind="quote", text="收到，明天给",
                      quote={"from_user": "wxid_a", "display_name": "", "content": "方案什么时候给？"}), name)
    assert row["summary"] == "回复 王芳：收到，明天给" and row["desc"] == "方案什么时候给？" and row["source"] == "group"
    row = to_row(_msg(username="room@chatroom", kind="quote", text="好的", quote={"from_user": "wxid_nobody", "content": ""}), name)
    assert row["summary"] == "回复 wxid_nobody：好的"                                   # 换不到名字就用 wxid
    row = to_row(_msg(kind="quote", text="好的", quote=None), name)
    assert row["summary"] == "好的"
    row = to_row(_msg(kind="system", text='"李娜"邀请"周杰"加入了群聊'), name)
    assert row["summary"] == '"李娜"邀请"周杰"加入了群聊'
    assert to_row(_msg(kind="chat_history", text="聊天记录"), name)["summary"] == "聊天记录"


def test_types_without_displayable_content_have_no_summary():
    """表情、视频、位置等：没有摘要，客户端显示"不支持该内容"。"""
    for kind in ("sticker", "video", "location", "contact_card", "other", "revoke", "call"):
        row = to_row(_msg(kind=kind, text=""), name)
        assert row["summary"] is None and row["text"] == "" and row["image"] is None, kind
    assert to_row(_msg(kind=None), name)["kind"] == "other"


def test_list_is_newest_first_and_filters_by_source():
    clock = FakeClock()
    recent = RecentMessages(maxlen=500, clock=clock)
    recent.add(_msg(text="1", username="wxid_a"))
    clock.advance(1)
    recent.add(_msg(text="2", username="room@chatroom", sender="wxid_z"))
    clock.advance(1)
    recent.add(_msg(text="3", username="wxid_b", svrid=""))
    rows = recent.list(limit=50, source="all", name=name)
    assert [r["text"] for r in rows] == ["3", "2", "1"]                    # 最新的在最前
    assert rows[1]["chat"] == "产品交流群" and rows[1]["sender"] == "张伟" and rows[1]["source"] == "group"
    assert rows[2]["chat"] == "王芳" and rows[0]["svrid"] == ""
    assert [r["text"] for r in recent.list(limit=2)] == ["3", "2"]
    assert [r["text"] for r in recent.list(source="group", name=name)] == ["2"]
    assert [r["text"] for r in recent.list(source="private", name=name)] == ["3", "1"]
    assert recent.list(limit=0) == []


def test_buffer_keeps_only_the_latest():
    clock = FakeClock()
    recent = RecentMessages(maxlen=3, clock=clock)
    for i in range(5):
        recent.add(_msg(text=str(i)))
    assert len(recent) == 3 and [r["text"] for r in recent.list()] == ["4", "3", "2"]


def test_context_for_ai():
    clock = FakeClock()
    recent = RecentMessages(clock=clock)
    chat = "room@chatroom"
    recent.add(_msg(username=chat, sender="wxid_z", text="很老的消息"))        # 超出 30 分钟
    clock.advance(2000)
    recent.add(_msg(username=chat, sender="wxid_z", text="在吗"))
    recent.add(_msg(username=chat, direction="out", sender="wxid_me", text="在的，请说"))
    recent.add(_msg(username=chat, sender="wxid_z", text="价格多少"))
    recent.add(_msg(username=chat, sender="wxid_z", kind="image", text=""))    # 非文本：不进上下文
    recent.add(_msg(username="wxid_a", text="另一个会话"))
    ctx = recent.context(chat, now=clock())
    assert ctx == [{"role": "user", "content": "在吗"}, {"role": "assistant", "content": "在的，请说"},
                   {"role": "user", "content": "价格多少"}]
    assert recent.context(chat, limit=2, now=clock()) == ctx[-2:]
    assert recent.context(chat, content_of=lambda m: "张伟: " + m["text"], now=clock())[0]["content"] == "张伟: 在吗"
    assert recent.context("wxid_nobody", now=clock()) == []


def test_name_resolver_refresh_and_fallback():
    clock = FakeClock()
    client = FakeClient()
    resolver = NameResolver(client, clock=clock)
    assert resolver.name("wxid_a") == ""                                   # 还没读联系人库
    client.contact_map = {"wxid_a": SimpleNamespace(display_name="客户王芳"), "wxid_b": SimpleNamespace(display_name="")}
    assert resolver.refresh() == 1 and resolver.name("wxid_a") == "客户王芳"
    client.contact_map = {"wxid_a": SimpleNamespace(display_name="新名字")}
    assert resolver.refresh() == 1 and resolver.name("wxid_a") == "客户王芳"  # 不到间隔不重读
    clock.advance(NameResolver.REFRESH)
    client.contact_error = RuntimeError("no database key")
    assert resolver.refresh() == 1 and resolver.name("wxid_a") == "客户王芳"  # 读失败保持上次的名字
    client.contact_error = None
    assert resolver.refresh(force=True) == 1 and resolver.name("wxid_a") == "新名字"
