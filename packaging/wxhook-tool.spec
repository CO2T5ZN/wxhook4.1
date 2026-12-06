# -*- mode: python ; coding: utf-8 -*-
"""wxhook 打包：三个 exe 共享一份运行时（MERGE 去重公共依赖）。

  wxhook-server.exe    网关（wxhook.server：fastapi + uvicorn + httpx + av/pillow 图片转码）
  wxhook-gateway.exe   连接器（research/gateway.py：frida 注入，含 gateway.js）
  wxhook-envcheck.exe  环境检测（wxhook.envcheck：纯检测，不碰微信进程）

构建（在仓库根目录）：
  .venv/Scripts/python.exe -m PyInstaller --noconfirm --clean packaging/wxhook-tool.spec \
      --distpath client/dist-bin --workpath client/dist-bin/build
产物：client/dist-bin/wxhook-tool/（wxhook-*.exe + _internal/）。
"""

import os

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
# uvicorn 在运行时经 importlib 挑选 loop / protocol 实现，静态分析追不全，这里整个收进来
server_hidden = collect_submodules("uvicorn") + collect_submodules("wxhook.automation")

a_server = Analysis(
    [os.path.join(SPECPATH, "entries", "wxhook_server.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[(os.path.join(ROOT, "wxhook", "static"), "wxhook/static")],
    hiddenimports=server_hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["frida", "tkinter"],
    noarchive=False,
)

a_gateway = Analysis(
    [os.path.join(ROOT, "research", "gateway.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[(os.path.join(ROOT, "research", "gateway.js"), "research")],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["fastapi", "uvicorn", "httpx", "pydantic", "av", "PIL", "tkinter"],
    noarchive=False,
)

a_envcheck = Analysis(
    [os.path.join(SPECPATH, "entries", "wxhook_envcheck.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["frida", "fastapi", "uvicorn", "httpx", "pydantic", "av", "PIL", "tkinter"],
    noarchive=False,
)

MERGE([a_server, a_gateway, a_envcheck])

pyz_server = PYZ(a_server.pure)
pyz_gateway = PYZ(a_gateway.pure)
pyz_envcheck = PYZ(a_envcheck.pure)

exe_server = EXE(
    pyz_server,
    a_server.scripts,
    [],
    exclude_binaries=True,
    name="wxhook-server",
    console=True,
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "client", "build", "icon.ico"),
)
exe_gateway = EXE(
    pyz_gateway,
    a_gateway.scripts,
    [],
    exclude_binaries=True,
    name="wxhook-gateway",
    console=True,
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "client", "build", "icon.ico"),
)
exe_envcheck = EXE(
    pyz_envcheck,
    a_envcheck.scripts,
    [],
    exclude_binaries=True,
    name="wxhook-envcheck",
    console=True,
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "client", "build", "icon.ico"),
)

COLLECT(
    exe_server,
    a_server.binaries,
    a_server.zipfiles,
    a_server.datas,
    exe_gateway,
    a_gateway.binaries,
    a_gateway.zipfiles,
    a_gateway.datas,
    exe_envcheck,
    a_envcheck.binaries,
    a_envcheck.zipfiles,
    a_envcheck.datas,
    strip=False,
    upx=False,
    name="wxhook-tool",
)
