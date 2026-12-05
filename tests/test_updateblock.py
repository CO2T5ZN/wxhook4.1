# -*- coding: utf-8 -*-
"""tests/test_updateblock.py — 升级器禁用：改名 / 占位 / deny 写入的幂等逻辑。

deny 调用在测试中打桩（不真改 ACL）；icacls 等价行为在真机上另行验证。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from wxhook import updateblock as ub  # noqa: E402


@pytest.fixture(autouse=True)
def stub_deny(monkeypatch):
    """测试不真改 ACL，只记录 _deny_write 的调用目标。"""
    calls: list[str] = []
    monkeypatch.setattr(ub, "_deny_write", lambda p: calls.append(p))
    return calls


def _make_ver_dir(tmp_path, ver="4.1.12.55", size=None):
    """构造一个版本目录，内含一个足尺寸假升级器。"""
    d = tmp_path / ver
    d.mkdir()
    size = ub._REAL_MIN_SIZE * 2 if size is None else size
    (d / ub.UPDATER).write_bytes(b"MZ" + bytes(size))
    return d


def test_rename_placeholder_deny(tmp_path, stub_deny):
    """真升级器 → 改名 + 占位 + deny 写入，三步齐全。"""
    d = _make_ver_dir(tmp_path)
    acts = ub.block_dir(str(d))
    assert "renamed updater -> .disabled" in acts
    assert "placeholder created" in acts
    assert "deny write" in acts
    assert (d / "WeixinUpdate.exe.disabled").stat().st_size >= ub._REAL_MIN_SIZE
    ph = d / ub.UPDATER
    assert ph.stat().st_size < ub._REAL_MIN_SIZE
    assert stub_deny == [str(ph)]


def test_idempotent(tmp_path, stub_deny):
    """第二次执行无任何动作（占位小文件在位即视为已保护）。"""
    d = _make_ver_dir(tmp_path)
    ub.block_dir(str(d))
    assert stub_deny == [str(d / ub.UPDATER)]   # 只 deny 过一次
    assert ub.block_dir(str(d)) == []


def test_updater_written_back(tmp_path, stub_deny):
    """微信若把真升级器写回原路径（ACL 被重置），再次执行会重新禁用。"""
    d = _make_ver_dir(tmp_path)
    ub.block_dir(str(d))
    (d / ub.UPDATER).write_bytes(bytes(ub._REAL_MIN_SIZE * 2))   # 模拟写回真升级器
    acts = ub.block_dir(str(d))
    assert "renamed updater -> .disabled" in acts


def test_small_file_left_alone(tmp_path, stub_deny):
    """原位已是小文件（先前占位残留）时不动它。"""
    d = _make_ver_dir(tmp_path, size=10)
    assert ub.block_dir(str(d)) == []
    assert not (d / (ub.UPDATER + ub.DISABLED_SUFFIX)).exists()


def test_bad_dir_rejected(tmp_path):
    """目录名不是版本号格式 → 拒绝处理。"""
    bad = tmp_path / "backup_old_..evil"
    bad.mkdir()
    with pytest.raises(ValueError):
        ub.block_dir(str(bad))


def test_version_dirs_filter(tmp_path):
    """只收数字段式版本号目录，且排序稳定。"""
    _make_ver_dir(tmp_path, ver="4.1.12.55")
    _make_ver_dir(tmp_path, ver="3.9.10.24")
    (tmp_path / "backup").mkdir()
    (tmp_path / "Uninstall.exe").write_bytes(b"x")
    names = [os.path.basename(x) for x in ub.version_dirs(str(tmp_path))]
    assert names == ["3.9.10.24", "4.1.12.55"]


def test_block_update_skip_lines(tmp_path, monkeypatch):
    """微信未安装 / 无版本目录时返回 skip 说明行，不抛异常。"""
    lines = ub.block_update(str(tmp_path / "nope" / "Weixin.exe"))
    assert lines and lines[0].startswith("skip")
    empty = tmp_path / "emptyroot"
    empty.mkdir()
    (empty / "Weixin.exe").write_bytes(b"MZ")
    lines = ub.block_update(str(empty / "Weixin.exe"))
    assert lines and lines[0].startswith("skip")
