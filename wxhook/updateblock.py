# -*- coding: utf-8 -*-
"""wxhook.updateblock — 阻止微信自动升级（保护 hook 目标版本）。

微信升级会替换版本目录里的 Weixin.dll，hook 偏移（offsets.py）随之失效。
本模块在服务启动时默认执行（环境变量 WXHOOK_BLOCK_UPDATE=0 可关）。

对每个版本目录 <安装目录>/<版本号>/WeixinUpdate.exe 做三层处理：
1. 改名为 WeixinUpdate.exe.disabled —— 主程序按原名唤不起升级器；
2. 原路径写一个几十字节的文本占位（非 PE，即便被调用也无法执行），注明用途；
3. 通过 advapi32 给占位文件加 Everyone-deny-write ACE（等价 icacls /deny *S-1-1-0:(W)），
   微信无法把真正的升级器写回原路径。

已知局限（社区一手反馈，见 BetterWX-UI#49）：
- 微信若换新版本号目录升级，新目录要等下次服务启动才会被处理；
- 服务端强制升级（版本过旧不给登录）时，任何本地手段都拦不住；
- Program Files 下改名/写文件需要管理员权限，普通权限启动会失败并记录原因。
"""
from __future__ import annotations

import ctypes as C
import os
import re
from pathlib import Path

UPDATER = "WeixinUpdate.exe"
DISABLED_SUFFIX = ".disabled"
PLACEHOLDER_TEXT = "wechat update blocked by wxhook (set WXHOOK_BLOCK_UPDATE=0 to disable this)"
_REAL_MIN_SIZE = 1 << 20   # 1 MB：真升级器 MB 级，占位文件几十字节，以此区分
_VER_RE = re.compile(r"\d+(\.\d+){3,}")

# ---- advapi32：给文件叠加 Everyone-deny-write ACE（纯 API，等价 icacls /deny *S-1-1-0:(W)）----
_SE_FILE_OBJECT = 1
_DACL_SI = 4              # DACL_SECURITY_INFORMATION
_DENY_ACCESS = 3
_TRUSTEE_IS_SID = 0
_WELL_KNOWN_GROUP = 5
_FILE_WRITE_DATA = 0x2
_EVERYONE_SID = bytes((1, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0))   # S-1-1-0（Everyone）

_TRUSTEE_fields = [
    ("pMultipleTrustee", C.c_void_p),
    ("MultipleTrusteeOperation", C.c_int),
    ("TrusteeForm", C.c_int),
    ("TrusteeType", C.c_int),
    ("ptstrName", C.c_void_p),
]


class _TRUSTEE(C.Structure):
    _fields_ = _TRUSTEE_fields


class _EXPLICIT_ACCESS(C.Structure):
    _fields_ = [
        ("grfAccessPermissions", C.c_uint32),
        ("grfAccessMode", C.c_int),
        ("grfInheritance", C.c_int),
        ("Trustee", _TRUSTEE),
    ]


_adv = C.WinDLL("advapi32", use_last_error=True)
_adv.GetNamedSecurityInfoW.argtypes = [
    C.c_wchar_p, C.c_uint32, C.c_uint32,
    C.POINTER(C.c_void_p), C.POINTER(C.c_void_p),
    C.POINTER(C.c_void_p), C.POINTER(C.c_void_p), C.POINTER(C.c_void_p),
]
_adv.GetNamedSecurityInfoW.restype = C.c_uint32
_adv.SetEntriesInAclW.argtypes = [
    C.c_uint32, C.POINTER(_EXPLICIT_ACCESS), C.c_void_p, C.POINTER(C.c_void_p),
]
_adv.SetEntriesInAclW.restype = C.c_uint32
_adv.SetNamedSecurityInfoW.argtypes = [
    C.c_wchar_p, C.c_uint32, C.c_uint32,
    C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p,
]
_adv.SetNamedSecurityInfoW.restype = C.c_uint32
_k32 = C.WinDLL("kernel32", use_last_error=True)
_k32.LocalFree.argtypes = [C.c_void_p]
_k32.LocalFree.restype = C.c_void_p


def _join(base: str, name: str) -> str:
    """拼接 base 与 name；防御性断言两段均不含 .. 成分。"""
    assert ".." not in base and ".." not in name
    return f"{base}{os.sep}{name}"


def version_dirs(root: str) -> list[str]:
    """微信安装目录下的版本号子目录（目录名严格为数字段式版本号，如 4.1.12.55）。

    root 先规范化为绝对路径；枚举出的目录名再经版本号正则校验。
    """
    out: list[str] = []
    root = os.path.realpath(root)
    assert ".." not in root
    try:
        with os.scandir(root) as it:
            for e in it:
                if e.is_dir(follow_symlinks=False) and _VER_RE.fullmatch(e.name):
                    out.append(_join(root, e.name))
    except OSError:
        return []
    return sorted(out)


def _deny_write(path: str) -> None:
    """给文件叠加 Everyone-deny-write ACE；保留原有 DACL，仅追加一条拒绝项。"""
    sid = C.create_string_buffer(_EVERYONE_SID)
    ea = _EXPLICIT_ACCESS(
        _FILE_WRITE_DATA, _DENY_ACCESS, 0,
        _TRUSTEE(None, 0, _TRUSTEE_IS_SID, _WELL_KNOWN_GROUP,
                 C.cast(sid, C.c_void_p).value))
    old = C.c_void_p()
    sd = C.c_void_p()
    r = _adv.GetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _DACL_SI,
                                   None, None, C.byref(old), None, C.byref(sd))
    if r:
        raise OSError(f"GetNamedSecurityInfoW failed: {r}")
    try:
        new = C.c_void_p()
        r = _adv.SetEntriesInAclW(1, C.byref(ea), old, C.byref(new))
        if r:
            raise OSError(f"SetEntriesInAclW failed: {r}")
        try:
            r = _adv.SetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _DACL_SI,
                                           None, None, new, None)
            if r:
                raise OSError(f"SetNamedSecurityInfoW failed: {r}")
        finally:
            _k32.LocalFree(new)
    finally:
        _k32.LocalFree(sd)


def block_dir(d: str) -> list[str]:
    """禁用单个版本目录里的升级器，返回动作明细（空列表 = 已是受保护状态）。

    d 先规范化并断言不含 .. 成分，目录名必须是数字段式版本号。
    """
    d = os.path.realpath(d)
    if ".." in d or not _VER_RE.fullmatch(os.path.basename(d)):
        raise ValueError(f"非法版本目录（须为数字段式版本号，不含路径穿越成分）: {d}")
    acts: list[str] = []
    src = _join(d, UPDATER)
    if os.path.isfile(src):
        if os.path.getsize(src) < _REAL_MIN_SIZE:
            return []   # 原位已是占位小文件，受保护状态
        try:   # 真升级器在位（或被微信写回）→ 改名禁用；.disabled 已存在时直接覆盖
            os.replace(src, src + DISABLED_SUFFIX)
            acts.append("renamed updater -> .disabled")
        except OSError as e:
            acts.append(f"rename failed: {e}")
            return acts   # 改不了名（权限不足 / 文件占用）就不继续，如实上报
    try:   # 原路径已空（或刚改名腾出）→ 写文本占位并拒绝写入
        Path(src).write_text(PLACEHOLDER_TEXT, encoding="ascii")
        acts.append("placeholder created")
        _deny_write(src)
        acts.append("deny write")
    except OSError as e:
        acts.append(f"protect failed: {e}")
    return acts


def block_update(exe: str | None = None) -> list[str]:
    """对微信安装目录下所有版本目录执行升级器禁用，返回日志行。

    exe 缺省时用 wxenv.find_exe() 定位；找不到微信时不抛异常（阻止更新是
    附加保护，不应阻塞服务启动），返回说明行。
    """
    try:
        if exe is None:
            from .wxenv import find_exe
            exe = find_exe()
        root = os.path.dirname(exe)
    except Exception as e:  # noqa: BLE001
        return [f"skip: {e}"]
    dirs = version_dirs(root)
    if not dirs:
        return [f"skip: no version dir under {root}"]
    lines: list[str] = []
    for d in dirs:
        acts = block_dir(d)
        lines.append(f"{os.path.basename(d)}: " + ("; ".join(acts) if acts else "already blocked"))
    return lines
