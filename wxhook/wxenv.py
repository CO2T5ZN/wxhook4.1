# -*- coding: utf-8 -*-
"""wxhook.wxenv — 微信运行环境发现：主进程 PID、安装路径、数据目录、拉起与登录。

- 主进程 PID：最早启动且加载 Weixin.dll 的 Weixin.exe（ctypes 枚举，无第三方依赖）。
- 安装路径：WXHOOK_EXE 环境变量 / 显式传入（绿色版）> 注册表 InstallPath > 卸载键 InstallLocation。
- 数据目录：WXHOOK_STORAGE 环境变量 > 注册表 FileSavePath > xwechat config ini > 文档默认目录；
  都读不到时抛 StorageError，引导设置 WXHOOK_STORAGE。
- 拉起 + 登录：普通方式启动（不用 Frida spawn，4.1.12.55 上 spawn 会在登录后被静默退出），
  再用 UIAutomation 组件句柄 Invoke“进入微信”按钮（不移动鼠标、窗口被挡也能点）。
"""
from __future__ import annotations

import ctypes as C
import ctypes.wintypes as W
import glob
import os
import re
import subprocess
import time
import winreg

WEIXIN_EXE = "Weixin.exe"
WEIXIN_DLL = "weixin.dll"
_REG_WEIXIN = r"Software\Tencent\Weixin"
_REG_UNINSTALL = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Weixin"


class StorageError(RuntimeError):
    """读不到微信数据目录（引导设置 WXHOOK_STORAGE）。"""


class WeixinNotFound(RuntimeError):
    """找不到 Weixin.exe（引导设置 WXHOOK_EXE 或确认已安装）。"""


class LoginError(RuntimeError):
    """微信已拉起但未完成登录（可能需要扫码 / 手机确认）。"""


# ---- 注册表 ----
def _reg_value(root, path: str, name: str):
    try:
        with winreg.OpenKey(root, path) as k:
            v, _ = winreg.QueryValueEx(k, name)
            return v
    except OSError:
        return None


# ---- 安装路径 ----
def find_exe(explicit: str | None = None) -> str:
    """定位 Weixin.exe。explicit / WXHOOK_EXE 为绿色版或自定义路径预留（可给 exe 或所在目录）。"""
    cands: list[str] = []
    for src in (explicit, os.environ.get("WXHOOK_EXE")):
        if src:
            src = os.path.expandvars(os.path.expanduser(src.strip().strip('"')))
            cands.append(os.path.join(src, WEIXIN_EXE) if os.path.isdir(src) else src)
    inst = _reg_value(winreg.HKEY_CURRENT_USER, _REG_WEIXIN, "InstallPath")
    if inst:
        cands.append(os.path.join(str(inst).strip('"'), WEIXIN_EXE))
    loc = _reg_value(winreg.HKEY_LOCAL_MACHINE, _REG_UNINSTALL, "InstallLocation")
    if loc:
        cands.append(os.path.join(str(loc).strip('"'), WEIXIN_EXE))
    for pf in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
               os.environ.get("ProgramW6432")):
        if pf:
            cands.append(os.path.join(pf, "Tencent", "Weixin", WEIXIN_EXE))
    for c in cands:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    raise WeixinNotFound(
        "找不到 Weixin.exe：请确认微信已安装，或设置环境变量 WXHOOK_EXE 指向绿色版 Weixin.exe（也可用 --exe 传入路径）")


# ---- 数据目录 ----
def _account_dirs(root: str) -> list[str]:
    out = []
    for d in glob.glob(os.path.join(root, "wxid_*")):
        if re.search(r"_\d+$", os.path.basename(d)) and os.path.isdir(os.path.join(d, "db_storage")):
            out.append(d)
    return out


def _resolve_root(path: str) -> str | None:
    """FileSavePath / ini 里可能存 xwechat_files 本身、其父目录、或直接含账号目录的路径。"""
    if not path:
        return None
    path = os.path.normpath(os.path.expandvars(os.path.expanduser(str(path).strip().strip('"'))))
    if os.path.basename(path).lower() == "xwechat_files" and os.path.isdir(path):
        return path
    sub = os.path.join(path, "xwechat_files")
    if os.path.isdir(sub):
        return sub
    if os.path.isdir(path) and _account_dirs(path):
        return path
    return None


def _pick_account(root: str) -> str | None:
    accs = _account_dirs(root)
    if not accs:
        return None
    if len(accs) == 1:
        return accs[0]
    # 多账号：优先最近登录的 wxid（xwechat\login\<wxid>），再按 db_storage 修改时间
    login = os.path.join(os.environ.get("APPDATA", ""), "Tencent", "xwechat", "login")
    if os.path.isdir(login):
        wxids = sorted(os.listdir(login),
                       key=lambda n: os.path.getmtime(os.path.join(login, n)), reverse=True)
        for wxid in wxids:
            for a in accs:
                if os.path.basename(a).startswith(wxid + "_"):
                    return a
    return max(accs, key=lambda a: os.path.getmtime(os.path.join(a, "db_storage")))


def _root_from_config() -> str | None:
    base = os.path.join(os.environ.get("APPDATA", ""), "Tencent", "xwechat", "config")
    for p in glob.glob(os.path.join(base, "*.ini")):
        try:
            with open(p, "rb") as f:
                txt = f.read(4096).decode("utf-8", "ignore").strip()
        except OSError:
            continue
        r = _resolve_root(txt)
        if r:
            return r
    return None


def storage_root() -> str:
    """返回账号的 db_storage 目录。读不到时抛 StorageError 引导设置 WXHOOK_STORAGE。"""
    env = os.environ.get("WXHOOK_STORAGE")
    if env:
        env = os.path.abspath(os.path.expandvars(os.path.expanduser(env.strip().strip('"'))))
        if os.path.isdir(env):
            return env
        raise StorageError("WXHOOK_STORAGE 指向的目录不存在：%s" % env)
    root = _resolve_root(_reg_value(winreg.HKEY_CURRENT_USER, _REG_WEIXIN, "FileSavePath"))
    if root is None:
        root = _root_from_config()
    if root is None:
        docs = os.path.join(os.path.expanduser("~"), "Documents", "xwechat_files")
        if os.path.isdir(docs):
            root = docs
    if root is None:
        raise StorageError(
            "读不到微信数据目录：请设置环境变量 WXHOOK_STORAGE 指向 "
            r"<数据目录>\xwechat_files\wxid_xxx_数字\db_storage（设置后重开终端生效）")
    acc = _pick_account(root)
    if acc is None:
        raise StorageError(
            "在 %s 下找不到账号数据目录（wxid_xxx_数字\\db_storage）：请先登录微信，"
            "或设置环境变量 WXHOOK_STORAGE 指向具体的 db_storage 目录" % root)
    return os.path.join(acc, "db_storage")


def wxid_of(storage_root: str) -> str:
    """从 db_storage 路径推出 wxid（目录名是 <wxid>_<数字>，去掉数字后缀）。"""
    return re.sub(r"_\d+$", "", os.path.basename(os.path.dirname(os.path.normpath(storage_root))))


# ---- 进程枚举（ctypes）----
_kernel32 = C.WinDLL("kernel32", use_last_error=True)
_psapi = C.WinDLL("psapi", use_last_error=True)


class _FILETIME(C.Structure):
    _fields_ = [("dwLowDateTime", W.DWORD), ("dwHighDateTime", W.DWORD)]


_psapi.EnumProcesses.argtypes = [C.POINTER(W.DWORD), W.DWORD, C.POINTER(W.DWORD)]
_psapi.EnumProcesses.restype = W.BOOL
_kernel32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
_kernel32.OpenProcess.restype = W.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = W.BOOL
_kernel32.GetProcessTimes.argtypes = [W.HANDLE] + [C.POINTER(_FILETIME)] * 4
_kernel32.GetProcessTimes.restype = W.BOOL
_kernel32.CloseHandle.argtypes = [W.HANDLE]
_kernel32.CloseHandle.restype = W.BOOL
_psapi.EnumProcessModulesEx.argtypes = [W.HANDLE, C.POINTER(W.HANDLE), W.DWORD, C.POINTER(W.DWORD), W.DWORD]
_psapi.EnumProcessModulesEx.restype = W.BOOL
_psapi.GetModuleFileNameExW.argtypes = [W.HANDLE, W.HANDLE, W.LPWSTR, W.DWORD]
_psapi.GetModuleFileNameExW.restype = W.DWORD

_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_VM_READ = 0x0010
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _has_module(h, name: str) -> bool:
    arr = (W.HANDLE * 4096)()
    needed = W.DWORD()
    if not _psapi.EnumProcessModulesEx(h, arr, C.sizeof(arr), C.byref(needed), 0x03):
        return False
    count = min(needed.value // C.sizeof(W.HANDLE), 4096)
    for i in range(count):
        buf = C.create_unicode_buffer(1024)
        if _psapi.GetModuleFileNameExW(h, arr[i], buf, 1024):
            if os.path.basename(buf.value).lower() == name:
                return True
    return False


def _processes() -> list[dict]:
    n = 4096
    while True:
        arr = (W.DWORD * n)()
        needed = W.DWORD()
        if not _psapi.EnumProcesses(arr, C.sizeof(arr), C.byref(needed)):
            return []
        count = needed.value // C.sizeof(W.DWORD)
        if count < n:
            pids = list(arr[:count])
            break
        n *= 2
    out = []
    for pid in pids:
        if pid == 0:
            continue
        h = _kernel32.OpenProcess(_PROCESS_QUERY_INFORMATION | _PROCESS_VM_READ, False, pid)
        can_modules = bool(h)
        if not h:
            h = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            buf = C.create_unicode_buffer(1024)
            size = W.DWORD(1024)
            exe = buf.value if _kernel32.QueryFullProcessImageNameW(h, 0, buf, C.byref(size)) else ""
            ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
            create = 0
            if _kernel32.GetProcessTimes(h, C.byref(ct), C.byref(et), C.byref(kt), C.byref(ut)):
                create = (ct.dwHighDateTime << 32) | ct.dwLowDateTime
            has_dll = _has_module(h, WEIXIN_DLL) if can_modules else False
            out.append({"pid": pid, "exe": exe, "create": create, "has_dll": has_dll})
        finally:
            _kernel32.CloseHandle(h)
    return out


def weixin_processes() -> list[dict]:
    """全部 Weixin.exe 进程（含启动时间、是否加载 Weixin.dll）。"""
    return [p for p in _processes() if os.path.basename(p["exe"]).lower() == WEIXIN_EXE.lower()]


def main_pid() -> int | None:
    """微信主进程：最早启动且加载 Weixin.dll 的那个；读不到模块时退化为最早启动的 Weixin.exe。"""
    procs = weixin_processes()
    if not procs:
        return None
    pool = [p for p in procs if p["has_dll"]] or procs
    return min(pool, key=lambda p: p["create"])["pid"]


# ---- 窗口枚举（ctypes）----
_user32 = C.WinDLL("user32", use_last_error=True)


class _RECT(C.Structure):
    _fields_ = [("left", C.c_long), ("top", C.c_long), ("right", C.c_long), ("bottom", C.c_long)]


_ENUMPROC = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
_user32.EnumWindows.argtypes = [_ENUMPROC, W.LPARAM]
_user32.EnumWindows.restype = W.BOOL
_user32.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
_user32.GetWindowThreadProcessId.restype = W.DWORD
_user32.IsWindowVisible.argtypes = [W.HWND]
_user32.IsWindowVisible.restype = W.BOOL
_user32.GetWindowRect.argtypes = [W.HWND, C.POINTER(_RECT)]
_user32.GetWindowRect.restype = W.BOOL
_user32.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
_user32.GetWindowTextW.restype = C.c_int
_user32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
_user32.GetClassNameW.restype = C.c_int


def _window_dpi(hwnd) -> int:
    try:
        _user32.GetDpiForWindow.argtypes = [W.HWND]
        _user32.GetDpiForWindow.restype = W.UINT
        return _user32.GetDpiForWindow(hwnd) or 96
    except Exception:  # noqa: BLE001 - 旧系统没有 GetDpiForWindow
        return 96


def windows(pid: int) -> list[dict]:
    """进程的可见顶层窗口（宽高换算成 96dpi 逻辑像素，跨 DPI 稳定）。"""
    res: list[dict] = []

    def cb(hwnd, _l):
        p = W.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, C.byref(p))
        if p.value == pid and _user32.IsWindowVisible(hwnd):
            r = _RECT()
            _user32.GetWindowRect(hwnd, C.byref(r))
            title = C.create_unicode_buffer(512)
            _user32.GetWindowTextW(hwnd, title, 512)
            cls = C.create_unicode_buffer(256)
            _user32.GetClassNameW(hwnd, cls, 256)
            dpi = _window_dpi(hwnd)
            res.append({"hwnd": hwnd, "title": title.value, "cls": cls.value,
                        "w": (r.right - r.left) * 96 // dpi, "h": (r.bottom - r.top) * 96 // dpi})
        return True

    _user32.EnumWindows(_ENUMPROC(cb), 0)
    return res


def find_login_window(pid: int):
    """登录窗口（逻辑约 294×387）：小尺寸且有标题的可见窗口。"""
    for w in windows(pid):
        if w["title"] and 240 <= w["w"] <= 480 and 330 <= w["h"] <= 700:
            return w["hwnd"]
    return None


def find_main_window(pid: int):
    """主窗口（逻辑宽 >= 700，约 851×746）：出现即代表已登录。"""
    for w in windows(pid):
        if w["w"] >= 700:
            return w["hwnd"]
    return None


# ---- 拉起与登录 ----
def launch(exe: str | None = None) -> int:
    """普通方式启动微信（不用 Frida spawn），返回启动进程 PID。"""
    path = find_exe(exe)
    p = subprocess.Popen([path], cwd=os.path.dirname(path), close_fds=True)
    return p.pid


def kill_weixin(wait: float = 10.0) -> None:
    """强制结束所有 Weixin.exe（含子进程）：无可用密钥时重登以捕获密钥。"""
    if not weixin_processes():
        return
    # taskkill 输出为 ANSI/GBK 中文：系统开 UTF-8 locale 时 text=True 的默认解码会崩，容错处理
    subprocess.run(["taskkill", "/F", "/T", "/IM", WEIXIN_EXE],
                   capture_output=True, text=True, errors="replace")
    deadline = time.time() + wait
    while time.time() < deadline and weixin_processes():
        time.sleep(0.3)


def wait_main_ready(timeout: float = 30.0) -> int | None:
    """等待主进程就绪（Weixin.dll 已加载，可注入 hook）；超时返回 None。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        pid = main_pid()
        if pid:
            return pid
        time.sleep(0.3)
    return None


def _invoke_login_button(hwnd, timeout: float = 10.0) -> bool:
    """用 UIAutomation 组件句柄点“进入微信”：先 InvokePattern，再按句柄矩形中心坐标点击。

    微信 4.1.x 的 UIA 树“按需暴露”（附着 UIA 客户端后才构建），故重试等待按钮出现；
    Qt 按钮的 InvokePattern 可能调用成功却不生效，坐标点击（wxauto 同款做法）作为可靠手段一并执行。
    """
    import uiautomation as auto

    win = auto.ControlFromHandle(hwnd)
    if win is None:
        return False

    def is_login_btn(c, depth):
        if c.ControlTypeName != "ButtonControl":
            return False
        nm = (c.Name or "").strip()
        return "进入微信" in nm or nm in ("登录", "登 录")

    deadline = time.time() + timeout
    while time.time() < deadline:
        btn = auto.FindControl(win, is_login_btn, maxDepth=16)
        if btn is not None:
            try:
                pat = btn.GetInvokePattern()
                if pat is not None:
                    pat.Invoke()
            except Exception:  # noqa: BLE001 - Pattern 不可用 / 元素失效
                pass
            try:
                btn.Click(simulateMove=False)   # 组件句柄矩形中心点击（不移动鼠标）
            except Exception:  # noqa: BLE001
                pass
            return True
        time.sleep(0.5)
    return False


def click_login(pid: int, timeout: float = 60.0) -> bool:
    """确保登录：主窗口出现即 True；否则周期性点登录按钮（给登录反应时间，避免连点）。"""
    deadline = time.time() + timeout
    next_click = 0.0
    while time.time() < deadline:
        if find_main_window(pid):
            return True
        hwnd = find_login_window(pid)
        if hwnd and time.time() >= next_click:
            _invoke_login_button(hwnd, timeout=8.0)
            next_click = time.time() + 3.0
        time.sleep(0.5)
    return find_main_window(pid) is not None


def ensure_running(exe: str | None = None, login_timeout: float = 60.0) -> int:
    """返回已登录的微信主进程 PID：没运行则拉起并组件句柄点击登录；已运行则按需补点登录。"""
    pid = main_pid()
    if pid is None:
        pid = launch(exe)
        if not click_login(pid, timeout=login_timeout):
            raise LoginError("微信已启动但未检测到登录完成（可能需要扫码 / 手机确认）：pid=%d" % pid)
        return main_pid() or pid
    if find_login_window(pid):
        click_login(pid, timeout=login_timeout)
    return pid


__all__ = ["StorageError", "WeixinNotFound", "LoginError", "find_exe", "storage_root", "wxid_of",
           "weixin_processes", "main_pid", "windows", "find_login_window", "find_main_window",
           "launch", "kill_weixin", "wait_main_ready", "click_login", "ensure_running"]