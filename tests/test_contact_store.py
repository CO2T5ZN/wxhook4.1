# -*- coding: utf-8 -*-
"""tests/test_contact_store.py — 联系人存储在合成库上的查询与多线程访问（不需要真实数据目录和密钥）。"""
import os
import sqlite3
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wxhook.contacts import ContactStore  # noqa: E402


def _store(tmp_path) -> ContactStore:
    """直接造一份已解密的 contact 库（跳过拷贝和解密），表结构与真实库一致的最小子集。"""
    store = ContactStore(str(tmp_path / "storage"), [], cache_dir=str(tmp_path / "cache"))
    conn = sqlite3.connect(store.plain_path)
    conn.executescript("""
        CREATE TABLE contact (id INTEGER PRIMARY KEY, username TEXT, nick_name TEXT, remark TEXT, alias TEXT,
                              local_type INT, delete_flag INT);
        CREATE TABLE chat_room (username TEXT, owner TEXT);
        CREATE TABLE chatroom_member (room_id INT, member_id INT);
        CREATE TABLE name2id (username TEXT);
        INSERT INTO contact VALUES (1, 'wxid_a', '张三', '客户张', 'zhangsan', 0, 0);
        INSERT INTO contact VALUES (2, 'wxid_b', '李娜', '', 'lina', 0, 0);
        INSERT INTO contact VALUES (3, 'wxid_gone', '已删除', '', '', 0, 1);
        INSERT INTO contact VALUES (4, 'room1@chatroom', '产品交流群', '产品群', '', 0, 0);
        INSERT INTO chat_room VALUES ('room1@chatroom', 'wxid_a');
        INSERT INTO name2id VALUES ('wxid_a');
        INSERT INTO name2id VALUES ('wxid_b');
        INSERT INTO chatroom_member VALUES (4, 1);
        INSERT INTO chatroom_member VALUES (4, 2);
    """)
    conn.commit()
    conn.close()
    return store


def test_queries_on_synthetic_db(tmp_path):
    store = _store(tmp_path)
    names = [c.username for c in store.contacts()]
    assert names == ["wxid_a", "wxid_b", "room1@chatroom"]            # 已删除的不返回
    assert [c.username for c in store.contacts(include_chatrooms=False)] == ["wxid_a", "wxid_b"]
    assert [c.display_name for c in store.find("张")] == ["客户张"]     # 备注优先于昵称
    assert [c.username for c in store.find("LIN")] == ["wxid_b"]       # 不区分大小写，匹配微信号
    rooms = store.chatrooms(with_members=True)
    assert len(rooms) == 1 and rooms[0].display_name == "产品群"
    assert [m.username for m in rooms[0].members] == ["wxid_a", "wxid_b"]
    assert list(store.contact_map()) == names


def test_same_store_can_be_queried_from_many_threads(tmp_path):
    """接口线程与自动化引擎线程共用一个存储：换线程查询不能报错（回归：sqlite 连接默认不允许跨线程）。"""
    store = _store(tmp_path)
    assert len(store.contacts()) == 3                       # 连接在主线程建立
    errors = []

    def worker():
        for _ in range(30):
            try:
                assert len(store.find("a")) >= 1
                assert len(store.contacts()) == 3
            except Exception as e:  # noqa: BLE001
                errors.append("%s: %s" % (type(e).__name__, e))
                return
    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
