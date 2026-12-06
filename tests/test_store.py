# -*- coding: utf-8 -*-
"""tests/test_store.py — 自动化持久化：设置的部分更新与校验、关键词增删改、定时任务与逐联系人结果、重开库后还在。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClock  # noqa: E402
from wxhook.automation import store as st  # noqa: E402
from wxhook.automation.ai import DEFAULT_PROMPT  # noqa: E402

WECOM = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc"


def _store(tmp_path, clock=None):
    return st.Store(str(tmp_path / "automation.db"), clock=clock or FakeClock())


def test_defaults(tmp_path):
    s = _store(tmp_path)
    assert s.get_setting("autoreply") == {"enabled": False, "scope": "all", "whitelist": [], "blacklist": [], "keyword_enabled": True}
    assert s.get_setting("ai") == {"enabled": False, "base_url": "https://api.openai.com/v1", "format": "openai",
                                   "model": "gpt-4o-mini", "api_key": "", "prompt": DEFAULT_PROMPT}
    assert s.get_setting("app") == {"auto_download": True, "offline_notify": False,
                                    "channels": {"wecom": False, "dingtalk": False}, "webhooks": {"wecom": "", "dingtalk": ""}}
    assert s.list_keywords() == [] and s.list_tasks() == []
    got = s.get_setting("app")
    got["channels"]["wecom"] = True                                  # 改返回值不能污染默认值
    assert s.get_setting("app")["channels"]["wecom"] is False


def test_update_autoreply_partial_and_validated(tmp_path):
    s = _store(tmp_path)
    out = s.update_autoreply({"enabled": True, "scope": "whitelist", "whitelist": [" wxid_a ", "wxid_b", "wxid_a", ""]})
    assert out == {"enabled": True, "scope": "whitelist", "whitelist": ["wxid_a", "wxid_b"], "blacklist": [], "keyword_enabled": True}
    assert s.update_autoreply({"keyword_enabled": False})["scope"] == "whitelist"     # 没传的字段保持
    assert s.get_setting("autoreply")["enabled"] is True
    with pytest.raises(ValueError, match="回复范围"):
        s.update_autoreply({"scope": "everyone"})
    with pytest.raises(ValueError, match="黑名单"):
        s.update_autoreply({"blacklist": "wxid_a"})
    with pytest.raises(ValueError, match="白名单"):
        s.update_autoreply({"whitelist": [1]})
    assert s.get_setting("autoreply")["scope"] == "whitelist"                          # 校验没过：什么都没改
    with pytest.raises(KeyError):
        s.get_setting("nope")


def test_update_ai(tmp_path):
    s = _store(tmp_path)
    with pytest.raises(ValueError, match="API Key"):
        s.update_ai({"enabled": True, "api_key": "  "})                # 没填 Key 不能开
    cfg = s.update_ai({"base_url": " https://api.deepseek.com/v1 ", "model": "deepseek-chat", "api_key": " sk-1 "})
    assert cfg["base_url"] == "https://api.deepseek.com/v1" and cfg["api_key"] == "sk-1" and cfg["enabled"] is False
    assert s.update_ai({"enabled": True})["enabled"] is True
    with pytest.raises(ValueError, match="消息格式"):
        s.update_ai({"format": "grpc"})
    assert s.update_ai({})["api_key"] == "sk-1"                        # 不传 api_key 保持原值
    assert s.update_ai({"api_key": None})["api_key"] == "sk-1"
    with pytest.raises(ValueError, match="API Key"):
        s.update_ai({"api_key": ""})                                     # 开着的时候不能把 Key 清空
    assert s.update_ai({"enabled": False, "api_key": ""})["api_key"] == ""   # 传空串才是清空
    assert s.update_ai({"prompt": "   "})["prompt"] == DEFAULT_PROMPT
    assert s.update_ai({"prompt": "自定义提示词"})["prompt"] == "自定义提示词"


def test_update_app(tmp_path):
    s = _store(tmp_path)
    with pytest.raises(ValueError, match="企业微信"):
        s.update_app({"offline_notify": True, "channels": {"wecom": True}})          # 开渠道前要先填地址
    out = s.update_app({"webhooks": {"wecom": WECOM}, "channels": {"wecom": True}, "auto_download": False})
    assert out == {"auto_download": False, "offline_notify": False,
                   "channels": {"wecom": True, "dingtalk": False}, "webhooks": {"wecom": WECOM, "dingtalk": ""}}
    s.update_app({"channels": {"dingtalk": 1}, "webhooks": {"dingtalk": " https://oapi.dingtalk.com/robot/send?access_token=t "}})
    assert s.get_setting("app")["channels"] == {"wecom": True, "dingtalk": True}
    assert s.get_setting("app")["webhooks"]["dingtalk"].startswith("https://oapi.dingtalk.com/")
    with pytest.raises(ValueError, match="提醒方式"):
        s.update_app({"channels": {"sms": True}})
    with pytest.raises(ValueError, match="钉钉"):
        s.update_app({"webhooks": {"dingtalk": WECOM}})                # 两个渠道的地址填反了
    assert s.get_setting("app")["auto_download"] is False


def test_keywords_crud(tmp_path):
    s = _store(tmp_path)
    k1 = s.add_keyword(" 价格 ", "您好，价目表已发送，请查收。")
    k2 = s.add_keyword("地址", "公司在南山区科技园 3 栋 501。")
    assert k1["id"] == 1 and k1["keyword"] == "价格" and k2["id"] == 2
    assert [k["keyword"] for k in s.list_keywords()] == ["价格", "地址"]           # 添加顺序
    with pytest.raises(ValueError, match="已经存在"):
        s.add_keyword("价格", "重复的")
    assert s.update_keyword(2, "地址", "搬家了")["reply"] == "搬家了"
    assert s.update_keyword(2, "新地址", "搬家了")["keyword"] == "新地址"
    with pytest.raises(ValueError, match="已经存在"):
        s.update_keyword(2, "价格", "x")
    with pytest.raises(KeyError):
        s.update_keyword(99, "a", "b")
    with pytest.raises(ValueError, match="不能为空"):
        s.add_keyword("   ", "回复")
    assert s.delete_keyword(1) is True and s.delete_keyword(1) is False
    assert [k["id"] for k in s.list_keywords()] == [2]


def _contacts(*ids):
    return [{"wxid": w, "name": "名字" + w} for w in ids]


def test_task_roundtrip_counts_and_order(tmp_path):
    clock = FakeClock()
    s = _store(tmp_path, clock)
    t = s.create_task(clock() + 60, "明早九点例会", "", "", _contacts("wxid_c", "room@chatroom", "wxid_a"))
    assert t["status"] == "pending" and t["counts"] == {"total": 3, "sent": 0, "failed": 0, "pending": 3}
    assert [c["wxid"] for c in t["contacts"]] == ["wxid_c", "room@chatroom", "wxid_a"]
    assert s.due_tasks(clock()) == []                                           # 还没到点
    assert [x["id"] for x in s.due_tasks(clock() + 61)] == [1]
    rows = s.list_results(1)
    assert [(r["wxid"], r["state"], r["is_group"], r["parts"]) for r in rows] == [
        ("wxid_c", "pending", False, []), ("room@chatroom", "pending", True, []), ("wxid_a", "pending", False, [])]
    assert s.get_result(1, "wxid_a")["name"] == "名字wxid_a" and s.get_result(1, "nobody") is None

    s.append_part(1, "wxid_c", "text", "s000001")
    s.set_part_state(1, "wxid_c", 0, "sent")
    s.set_result(1, "wxid_c", "sent", done_at=5)
    s.append_part(1, "room@chatroom", "text", "s000002")
    assert s.get_result(1, "wxid_c")["parts"] == [{"kind": "text", "id": "s000001", "state": "sent", "error": None}]
    assert s.get_result(1, "room@chatroom")["state"] == "sending"
    assert s.get_task(1)["counts"] == {"total": 3, "sent": 1, "failed": 0, "pending": 2}
    assert s.skip_remaining(1, "任务已取消，未发送", 9) == 2                    # 发送中的和没发的都算未发送
    assert s.get_task(1)["counts"] == {"total": 3, "sent": 1, "failed": 0, "pending": 2}
    assert s.get_result(1, "wxid_a")["error"] == "任务已取消，未发送"
    s.set_task_status(1, "cancelled", finished_at=9)
    assert s.get_task(1)["status"] == "cancelled" and s.get_task(1)["finished_at"] == 9
    assert [x["id"] for x in s.list_tasks(status="cancelled")] == [1] and s.list_tasks(status="pending") == []


def test_persists_across_reopen(tmp_path):
    path = str(tmp_path / "automation.db")
    s = st.Store(path)
    s.update_autoreply({"enabled": True, "scope": "group"})
    s.add_keyword("价格", "价目表已发送")
    s.create_task(1_800_000_100, "文本", "", "", _contacts("wxid_a"))
    s.close()
    s2 = st.Store(path)
    assert s2.get_setting("autoreply")["scope"] == "group" and s2.get_setting("autoreply")["enabled"] is True
    assert [k["keyword"] for k in s2.list_keywords()] == ["价格"]
    assert s2.get_task(1)["counts"]["total"] == 1 and s2.list_results(1)[0]["wxid"] == "wxid_a"
