# -*- coding: utf-8 -*-
"""tests/test_envcheck.py — 环境检测：版本判定与各分支的结果。全部用临时目录和假函数，不碰真实微信环境。"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wxhook import envcheck, wxenv  # noqa: E402
from wxhook.offsets import DLL_DOWNLOAD_URL, DLL_VERSION  # noqa: E402

OLD = "4.1.10.27"


def _install(root, versions=(), dll_in=None):
    """造一个假的微信安装目录：Weixin.exe + 若干版本目录（可在指定版本里放 Weixin.dll）。"""
    Path(root).mkdir(parents=True, exist_ok=True)
    exe = str(Path(root) / wxenv.WEIXIN_EXE)
    Path(exe).write_bytes(b"MZ")
    for v in versions:
        Path(root, v).mkdir()
        if v == dll_in:
            Path(root, v, wxenv.WEIXIN_DLL).write_bytes(b"MZ" * 16)
    Path(root, "resources").mkdir()          # 非版本号目录，应被忽略
    return exe


def _fake_env(monkeypatch, exe, pid=None, running_exe=None, storage_error=None):
    """把环境探测函数换成固定结果；storage_error 给了值就让数据目录读取失败。"""
    monkeypatch.setattr(wxenv, "find_exe", lambda explicit=None: exe)
    monkeypatch.setattr(wxenv, "main_pid", lambda: pid)
    monkeypatch.setattr(wxenv, "weixin_processes",
                        lambda: [{"pid": pid, "exe": running_exe or exe, "create": 0, "has_dll": True}] if pid else [])
    monkeypatch.setattr(wxenv, "wxid_of", lambda storage: "wxid_test")
    monkeypatch.setattr(envcheck.updateblock, "block_update", lambda exe=None: ["%s: already blocked" % DLL_VERSION])
    if storage_error:
        def storage():
            raise wxenv.StorageError(storage_error)
        monkeypatch.setattr(wxenv, "storage_root", storage)
    else:
        monkeypatch.setattr(wxenv, "storage_root", lambda: str(Path(exe).parent / "db_storage"))
    monkeypatch.setattr(envcheck.keysmod, "load_db_pages",
                        lambda s: [("a.db", b"\x00" * 4096), ("b.db", b"\x00" * 4096)])
    monkeypatch.setattr(envcheck.keysmod, "load_valid_keys", lambda root, wxid, pages: ({"a.db": {"key": "00"}}, None))


def test_pick_version_prefers_running_then_highest():
    dirs = [OLD, "4.1.9.2", DLL_VERSION]
    assert envcheck.pick_version(dirs) == DLL_VERSION                              # 没运行：取最高的
    assert envcheck.pick_version(dirs, r"D:\Weixin\%s\Weixin.exe" % OLD) == OLD     # 在运行：以运行中的为准
    assert envcheck.pick_version(dirs, r"D:\Weixin\Weixin.exe") == DLL_VERSION      # 运行路径不在版本目录里：退回最高
    assert envcheck.pick_version([]) is None


def test_check_ok_when_supported_version_installed(tmp_path, monkeypatch):
    exe = _install(tmp_path, [OLD, DLL_VERSION], dll_in=DLL_VERSION)
    _fake_env(monkeypatch, exe, pid=26404)
    res = envcheck.check()
    assert res["ok"] and res["version_ok"] and res["version"] == DLL_VERSION
    assert res["exe"] == exe and res["install_root"] == str(tmp_path)
    assert res["weixin_pid"] == 26404 and res["updater"] == ["%s: already blocked" % DLL_VERSION]
    assert res["keys"] == {"solved": 1, "total": 2} and res["wxid"] == "wxid_test"
    assert res["dll_sha256_match"] is False          # 假 DLL 不是目标文件；字段有值说明比对确实执行了
    assert res["error"] is None and res["storage_error"] is None


def test_check_version_mismatch(tmp_path, monkeypatch):
    exe = _install(tmp_path, [OLD], dll_in=OLD)
    _fake_env(monkeypatch, exe)
    res = envcheck.check()
    assert not res["ok"] and not res["version_ok"] and res["version"] == OLD
    assert OLD in res["version_message"] and DLL_VERSION in res["version_message"]
    assert res["download_url"] == DLL_DOWNLOAD_URL
    assert res["dll_sha256_match"] is None           # 版本不符就不比对了


def test_check_running_version_wins_over_installed(tmp_path, monkeypatch):
    """两个版本都装了，但正在运行的是旧版：按运行中的版本判定。"""
    exe = _install(tmp_path, [OLD, DLL_VERSION], dll_in=DLL_VERSION)
    _fake_env(monkeypatch, exe, pid=1, running_exe=str(Path(tmp_path, OLD, wxenv.WEIXIN_EXE)))
    res = envcheck.check()
    assert res["version"] == OLD and not res["version_ok"]


def test_check_no_version_dirs(tmp_path, monkeypatch):
    exe = _install(tmp_path)
    _fake_env(monkeypatch, exe)
    res = envcheck.check()
    assert not res["ok"] and res["version"] is None and "版本目录" in res["version_message"]


def test_explicit_dir_is_used_strictly(tmp_path, monkeypatch):
    """用户手选的位置：里面有 Weixin.exe 就只认它；没有就报错，不回退到自动查找。"""
    exe = _install(tmp_path / "picked", [DLL_VERSION], dll_in=DLL_VERSION)
    _fake_env(monkeypatch, "should-not-be-used")
    assert envcheck.check(str(tmp_path / "picked"))["exe"] == exe
    assert envcheck.check('"%s"' % exe)["exe"] == exe          # 从资源管理器复制来的带引号路径也能用

    def boom(explicit=None):
        raise AssertionError("所选位置无效时不应调用自动查找")
    monkeypatch.setattr(wxenv, "find_exe", boom)
    res = envcheck.check(str(tmp_path / "nowhere"))
    assert res["error"] == "invalid_dir" and not res["ok"] and res["exe"] is None
    assert "Weixin.exe" in res["message"]


def test_check_reports_not_found_and_internal_errors(tmp_path, monkeypatch):
    def not_found(explicit=None):
        raise wxenv.WeixinNotFound("找不到 Weixin.exe")
    monkeypatch.setattr(wxenv, "find_exe", not_found)
    res = envcheck.check()
    assert res["error"] == "weixin_not_found" and "Weixin.exe" in res["message"] and not res["ok"]
    assert res["version_ok"] is False

    def broken(explicit=None):
        raise RuntimeError("boom")
    monkeypatch.setattr(wxenv, "find_exe", broken)
    res = envcheck.check()
    assert res["error"] == "internal" and "boom" in res["message"]


def test_storage_error_does_not_fail_the_check(tmp_path, monkeypatch):
    """数据目录读不到只如实上报：密钥可以之后由连接器在登录时捕获，不算环境不过关。"""
    exe = _install(tmp_path, [DLL_VERSION], dll_in=DLL_VERSION)
    _fake_env(monkeypatch, exe, storage_error="读不到微信数据目录")
    res = envcheck.check(with_hash=False)
    assert res["ok"] and res["storage_error"] == "读不到微信数据目录"
    assert res["keys"] == {"solved": 0, "total": 0}


def test_main_json_is_one_ascii_line(tmp_path, monkeypatch, capsys):
    seen = {}

    def fake_check(explicit=None, with_hash=True):
        seen.update(explicit=explicit, with_hash=with_hash)
        return {"ok": True, "version_message": "与客户端适配", "exe": str(tmp_path / "微信")}
    monkeypatch.setattr(envcheck, "check", fake_check)
    assert envcheck.main(["--json", "--no-hash", "--exe", r"D:\微信"]) == 0
    out = capsys.readouterr().out
    assert seen == {"explicit": r"D:\微信", "with_hash": False}
    assert out.count("\n") == 1 and out.isascii()          # 不依赖控制台编码
    assert json.loads(out)["version_message"] == "与客户端适配"


def test_main_text_report(tmp_path, monkeypatch, capsys):
    exe = _install(tmp_path, [DLL_VERSION], dll_in=DLL_VERSION)
    _fake_env(monkeypatch, exe, pid=7)
    assert envcheck.main([]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 7
    assert lines[0].startswith("微信安装目录") and "PID 7" in lines[2]
    assert lines[-1].endswith("环境就绪")
