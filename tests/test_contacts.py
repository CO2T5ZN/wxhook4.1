# -*- coding: utf-8 -*-
"""联系人存储测试：只在本机配置了真实数据目录（环境变量 WXHOOK_STORAGE）且有数据库密钥时运行；
否则自动跳过。断言只使用通用信息（文件传输助手 / 数量），不含任何真实账号标识。"""
import os
import re
import pytest

from wxhook import db as dbmod
from wxhook.contacts import ContactStore

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORAGE = os.environ.get("WXHOOK_STORAGE", r"D:\xwechat_files\wxid_example_5969\db_storage")
WXID = re.sub(r"_\d+$", "", os.path.basename(os.path.dirname(STORAGE)))

_has_local = (os.environ.get("WXHOOK_STORAGE") or "").endswith("db_storage") and \
    os.path.exists(os.path.join(dbmod.keys_dir(ROOT, WXID), "dbkeys_map.json"))
pytestmark = pytest.mark.skipif(not _has_local, reason="requires local WXHOOK_STORAGE + db keys (live integration test)")


def test_contact_store():
    keys = dbmod.load_wxid_keys(ROOT, WXID)
    store = ContactStore(STORAGE, keys, cache_dir=os.path.join(ROOT, "work", "cache"))
    contacts = store.contacts()
    assert len(contacts) > 0
    fh = [c for c in contacts if c.username == "filehelper"]
    assert fh and fh[0].display_name == "文件传输助手"
    rooms = store.chatrooms(with_members=True)
    assert isinstance(rooms, list)
    assert any(c.display_name.startswith("文件传输") for c in store.find("文件传输"))
