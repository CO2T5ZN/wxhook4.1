# -*- coding: utf-8 -*-
"""tests/test_keys.py — 密钥缓存的读取、失效过滤与旧位置迁移。校验函数换成假的，不需要真实加密库。"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wxhook import db as dbmod  # noqa: E402
from wxhook import keys  # noqa: E402

GOOD = "11" * 32
STALE = "22" * 32
PAGE = b"\x00" * keys.PAGE


def _only_good(page1, key):
    return key.hex() == GOOD


def test_load_db_pages_reads_first_page_of_each_db(tmp_path):
    Path(tmp_path, "db_storage", "a", "one.db").parent.mkdir(parents=True)
    Path(tmp_path, "db_storage", "a", "one.db").write_bytes(PAGE + b"tail")
    Path(tmp_path, "db_storage", "short.db").write_bytes(b"\x00" * 100)     # 不足一页：跳过
    Path(tmp_path, "db_storage", "note.txt").write_text("x", encoding="utf-8")
    dbs = keys.load_db_pages(str(tmp_path / "db_storage"))
    assert [len(page) for _, page in dbs] == [keys.PAGE]
    rel = dbs[0][0]
    assert os.path.basename(rel) == "one.db" and not os.path.isabs(rel)


def test_valid_key_map_drops_stale_and_broken_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "verify_key", _only_good)
    path = tmp_path / "dbkeys_map.json"
    path.write_text(json.dumps({
        "a.db": {"key": GOOD},
        "b.db": {"key": STALE},          # 微信升级后重新派生过的库：旧密钥解不开了
        "gone.db": {"key": GOOD},        # 库已不存在
        "nokey.db": {"src": "x"},        # 条目残缺
        "badhex.db": {"key": "zz"},
        "notdict": 1,
    }), encoding="utf-8")
    pages = {rel: PAGE for rel in ("a.db", "b.db", "nokey.db", "badhex.db", "notdict")}    # gone.db 已经没有库文件
    assert list(keys.valid_key_map(str(path), pages)) == ["a.db"]
    assert keys.valid_key_map(str(tmp_path / "missing.json"), pages) == {}    # 还没有缓存文件


def test_load_valid_keys_migrates_legacy_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "verify_key", lambda page1, key: True)
    pages = {"a.db": PAGE, "b.db": PAGE}
    legacy = tmp_path / "logs" / "dbkeys_map.json"
    legacy.parent.mkdir()
    cached = {"a.db": {"key": GOOD}, "b.db": {"key": STALE}}
    legacy.write_text(json.dumps(cached), encoding="utf-8")

    keymap, note = keys.load_valid_keys(str(tmp_path), "wxid_abc", pages)
    assert keymap == cached and note and "migrated 2 legacy keys" in note
    new_path = Path(dbmod.keys_dir(str(tmp_path), "wxid_abc"), "dbkeys_map.json")
    assert json.loads(new_path.read_text(encoding="utf-8")) == cached
    assert legacy.exists()                          # 旧文件保留不动

    keymap2, note2 = keys.load_valid_keys(str(tmp_path), "wxid_abc", pages)
    assert keymap2 == cached and note2 is None      # 已迁移：之后直接读新位置
    monkeypatch.setattr(dbmod, "verify_key", _only_good)
    assert list(keys.load_valid_keys(str(tmp_path), "wxid_abc", pages)[0]) == ["a.db"]   # 每次用之前都重新校验


def test_load_valid_keys_without_any_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "verify_key", _only_good)
    assert keys.load_valid_keys(str(tmp_path), "wxid_new", {"a.db": PAGE}) == ({}, None)
