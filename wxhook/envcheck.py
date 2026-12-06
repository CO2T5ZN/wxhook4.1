# -*- coding: utf-8 -*-
r"""wxhook.envcheck — 环境检测（桌面客户端启动时调用）。

逐项检查：微信安装目录、版本是否符合、微信进程、升级器是否已禁用、数据目录、解密密钥缓存。

用法: python -m wxhook.envcheck [--exe 路径] [--json] [--no-hash]
  --exe 路径   用户手选的安装目录或 Weixin.exe。给了就只认这个位置（里面没有 Weixin.exe 直接报错，
               不会悄悄回退到注册表里的安装路径）；不传则按注册表 / 环境变量 WXHOOK_EXE / 默认路径查找
  --json       只输出一行 JSON（纯 ASCII，给客户端解析）；不加则打印给人看的文字
  --no-hash    跳过 Weixin.dll 的 SHA256 比对（默认比对，约半秒）

退出码恒为 0，结果看输出：ok 为 true 才可以继续启动连接器和网关。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

from . import keys as keysmod
from . import updateblock, wxenv
from .offsets import DLL_DOWNLOAD_URL, DLL_SHA256, DLL_VERSION

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ver_key(version: str) -> tuple:
    """"4.1.12.55" -> (4, 1, 12, 55)，用于比大小。"""
    try:
        return tuple(int(x) for x in version.split("."))
    except ValueError:
        return ()


def pick_version(version_dirs: list[str], running_exe: str | None = None) -> str | None:
    """检测到的版本：微信在运行就取主进程所在的版本目录；否则取版本目录里最高的一个。"""
    if running_exe:
        name = os.path.basename(os.path.dirname(os.path.normpath(running_exe)))
        if name in version_dirs:
            return name
    return max(version_dirs, key=_ver_key) if version_dirs else None


def _explicit_exe(p: str) -> str | None:
    p = os.path.expandvars(os.path.expanduser(p.strip().strip('"')))
    if os.path.isdir(p):
        p = os.path.join(p, wxenv.WEIXIN_EXE)
    return os.path.abspath(p) if os.path.isfile(p) else None


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _version_message(out: dict) -> str:
    if not out["version_dirs"]:
        return "安装目录下没有版本目录（形如 %s）" % DLL_VERSION
    if out["version"] != DLL_VERSION:
        return "检测到 %s，不受支持，需要 %s" % (out["version"], DLL_VERSION)
    if not out["version_ok"]:
        return "版本目录里没有 %s" % wxenv.WEIXIN_DLL
    return "%s，与客户端适配" % DLL_VERSION


def _fill(out: dict, explicit: str | None, with_hash: bool) -> None:
    if explicit:
        out["exe"] = _explicit_exe(explicit)
        if not out["exe"]:
            out.update(error="invalid_dir", message="所选目录里没有 %s，请选择微信的安装目录" % wxenv.WEIXIN_EXE)
            return
    else:
        out["exe"] = wxenv.find_exe()
    root = os.path.dirname(out["exe"])
    out["install_root"] = root
    out["updater"] = updateblock.block_update(out["exe"])   # 幂等：已禁用只是确认，没禁用就地处理
    dirs = [os.path.basename(d) for d in updateblock.version_dirs(root)]
    out["version_dirs"] = dirs
    pid = wxenv.main_pid()
    out["weixin_pid"] = pid
    running = None
    if pid:
        running = next((p.get("exe") for p in wxenv.weixin_processes() if p.get("pid") == pid), None)
    version = pick_version(dirs, running)
    out["version"] = version
    dll = os.path.join(root, version, wxenv.WEIXIN_DLL) if version else ""
    out["version_ok"] = version == DLL_VERSION and os.path.isfile(dll)
    out["version_message"] = _version_message(out)
    if out["version_ok"] and with_hash:
        out["dll_sha256_match"] = sha256_of(dll) == DLL_SHA256.lower()
    _fill_keys(out)
    out["ok"] = out["version_ok"]


def _fill_keys(out: dict) -> None:
    """数据目录与密钥缓存。读不到不算环境不过关：连接器会在登录时捕获密钥。"""
    try:
        storage = wxenv.storage_root()
    except wxenv.StorageError as e:
        out["storage_error"] = str(e)
        return
    out["storage_root"] = storage
    try:
        wxid = wxenv.wxid_of(storage)
        pages = dict(keysmod.load_db_pages(storage))
        keymap, _ = keysmod.load_valid_keys(ROOT, wxid, pages)
        out.update(wxid=wxid, keys={"solved": len(keymap), "total": len(pages)})
    except Exception as e:  # noqa: BLE001
        out["storage_error"] = "读取密钥缓存失败：%s: %s" % (type(e).__name__, e)


def check(explicit: str | None = None, with_hash: bool = True) -> dict:
    """检测环境，任何情况下都不抛异常，结果全部放在返回的字典里。"""
    out = {"ok": False, "error": None, "message": None, "exe": None, "install_root": None,
           "version": None, "version_dirs": [], "supported_version": DLL_VERSION, "version_ok": False,
           "version_message": None, "dll_sha256_match": None, "weixin_pid": None, "updater": [],
           "storage_root": None, "storage_error": None, "wxid": "", "keys": {"solved": 0, "total": 0},
           "download_url": DLL_DOWNLOAD_URL}
    try:
        _fill(out, explicit, with_hash)
    except wxenv.WeixinNotFound as e:
        out.update(error="weixin_not_found", message=str(e))
    except Exception as e:  # noqa: BLE001 - 检测本身出错也要如实返回，不能把客户端带崩
        out.update(error="internal", message="%s: %s" % (type(e).__name__, e))
    return out


def render(out: dict) -> list[str]:
    """给人看的检测报告（顺序与客户端启动页的五项一致）。"""
    mark = lambda ok: "通过" if ok else "不通过"   # noqa: E731
    keys = out["keys"]
    return [
        "微信安装目录  %s  [%s]" % (out["exe"] or (out["message"] or "未检测到"), mark(bool(out["exe"]))),
        "微信版本      %s  [%s]" % (out["version_message"] or "未能识别", mark(out["version_ok"])),
        "微信进程      %s" % ("运行中，主进程 PID %s" % out["weixin_pid"] if out["weixin_pid"] else "未运行"),
        "微信升级器    %s" % ("；".join(out["updater"]) or "未检查"),
        "微信数据目录  %s" % (out["storage_error"] or out["storage_root"] or "未检查"),
        "解密密钥      已缓存 %d/%d" % (keys["solved"], keys["total"]),
        "结论          %s" % ("环境就绪" if out["ok"] else "环境未就绪"),
    ]


def main(argv=None) -> int:
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(prog="python -m wxhook.envcheck", description="检测微信环境是否满足 wxhook 的运行条件")
    ap.add_argument("--exe", help="用户手选的安装目录或 Weixin.exe（只认这个位置）")
    ap.add_argument("--json", action="store_true", help="只输出一行 JSON")
    ap.add_argument("--no-hash", action="store_true", help="跳过 Weixin.dll 的 SHA256 比对")
    a = ap.parse_args(argv)
    res = check(a.exe, with_hash=not a.no_hash)
    if a.json:   # 纯 ASCII 输出，不依赖控制台编码
        print(json.dumps(res))
    else:
        for line in render(res):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
