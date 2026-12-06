#!/usr/bin/env python3
"""wxhook 发布打包：把客户端、网关、连接器都打成 exe，产出一个可直接发布的 zip。

产物（都在 client/dist/ 下）：
  win-unpacked/            便携目录：wxhook.exe + resources/app（界面）+ resources/bin（三个命令行 exe）
  wxhook-v<版本>-win64.zip 上面这个目录的 zip，发布 releases 用

用法（在仓库根目录，PowerShell / pwsh 或 Git Bash 都行）：
  .venv/Scripts/python.exe scripts/build_release.py            # 全部
  .venv/Scripts/python.exe scripts/build_release.py --skip-tool    # 重打客户端（PyInstaller 产物没变时）
  .venv/Scripts/python.exe scripts/build_release.py --skip-client  # 重打工具 exe（界面代码没变时）

步骤：
  1. PyInstaller 打三个命令行 exe（spec：packaging/wxhook-tool.spec，三 exe 共享一份运行时）
  2. electron-builder 打桌面客户端（配置：client/electron-builder.yml，便携目录版）
     并把第 1 步的产物作为 extraResources 放进 resources/bin/
  3. 组装 zip：win-unpacked 的内容 + 使用说明.txt

前置条件：.venv 已按 README 建好（依赖装全）；Node 22 + corepack；第一次会自动
`pnpm install`（electron-builder 是新增的 devDependency）并安装 pyinstaller。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
CLIENT = ROOT / "client"
TOOL_DIST = CLIENT / "dist-bin" / "wxhook-tool"
BUILDER_DIST = CLIENT / "dist" / "win-unpacked"
RELEASE_STAGE = CLIENT / "dist" / "release"
PYINSTALLER_SPEC = ROOT / "packaging" / "wxhook-tool.spec"


def run(cmd: list[str], **kwargs) -> None:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, cwd=str(ROOT), **kwargs)


def resolve_node_tool(name: str) -> str:
    """corepack / pnpm 在 Windows 上是 .cmd 垫片：subprocess 按名字找不到（只补 .exe），要解析全路径并经 cmd /c 调用。"""
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"找不到 {name}：需要 Node.js 22 + corepack（见 README）")
    return path


def run_node_tool(name: str, args: list[str], **kwargs) -> None:
    path = resolve_node_tool(name)
    if path.lower().endswith((".cmd", ".bat")):
        run(["cmd", "/c", path, *args], **kwargs)
    else:
        run([path, *args], **kwargs)


def pnpm(*args: str) -> None:
    run_node_tool("corepack", ["pnpm", "--dir", str(CLIENT), *args])


def ensure_pyinstaller() -> None:
    probe = subprocess.run(
        [str(VENV_PYTHON), "-m", "PyInstaller", "--version"],
        capture_output=True,
        text=True,
    )
    if probe.returncode == 0:
        print(f"PyInstaller {probe.stdout.strip()} 已安装")
        return
    print("安装 PyInstaller …")
    # venv 可能是 uv 建的（没有 pip 模块）：优先 uv pip，退化到 python -m pip
    if shutil.which("uv"):
        run(["uv", "pip", "install", "--python", VENV_PYTHON, "pyinstaller>=6.14,<8"])
    else:
        run([str(VENV_PYTHON), "-m", "pip", "install", "pyinstaller>=6.14,<8"])


def build_tool() -> None:
    ensure_pyinstaller()
    run(
        [
            VENV_PYTHON,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            PYINSTALLER_SPEC,
            "--distpath",
            CLIENT / "dist-bin",
            "--workpath",
            CLIENT / "dist-bin" / "build",
        ]
    )
    for exe in ("wxhook-server.exe", "wxhook-gateway.exe", "wxhook-envcheck.exe"):
        if not (TOOL_DIST / exe).is_file():
            raise SystemExit(f"PyInstaller 产物缺失：{TOOL_DIST / exe}")


def build_client() -> None:
    if not (CLIENT / "node_modules" / ".pnpm").exists():
        pnpm("install")
    # 先编译主进程 / 预加载 / 界面（out/）。不编译的话 electron-builder 会把上一次的旧产物打进包里
    pnpm("run", "build")
    # electron-builder 的辅助二进制（rcedit 等）走国内镜像；electron 本体用本地已装好的（见 electron-builder.yml）
    env = {
        **__import__("os").environ,
        "ELECTRON_BUILDER_BINARIES_MIRROR": "https://npmmirror.com/mirrors/electron-builder-binaries/",
    }
    run_node_tool("corepack", ["pnpm", "--dir", str(CLIENT), "exec", "electron-builder", "--dir"], env=env)
    if not (BUILDER_DIST / "wxhook.exe").is_file():
        raise SystemExit(f"electron-builder 产物缺失：{BUILDER_DIST / 'wxhook.exe'}")
    for exe in ("wxhook-server.exe", "wxhook-gateway.exe", "wxhook-envcheck.exe"):
        if not (BUILDER_DIST / "resources" / "bin" / exe).is_file():
            raise SystemExit(f"工具 exe 没进包：{BUILDER_DIST / 'resources' / 'bin' / exe}")


def build_zip() -> Path:
    version = json.loads((CLIENT / "package.json").read_text(encoding="utf-8"))["version"]
    name = f"wxhook-v{version}-win64"
    if RELEASE_STAGE.exists():
        shutil.rmtree(RELEASE_STAGE)
    payload = RELEASE_STAGE / name
    shutil.copytree(BUILDER_DIST, payload / "wxhook")
    shutil.copy2(ROOT / "packaging" / "使用说明.txt", payload / "wxhook" / "使用说明.txt")
    out = CLIENT / "dist" / f"{name}.zip"    # 不用 with_suffix：名字里 0.1.0 的点会被当成后缀替换掉
    print("+ 打 zip：", out, flush=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file in sorted(payload.rglob("*")):
            if file.is_file():
                zf.write(file, file.relative_to(payload))
    shutil.rmtree(RELEASE_STAGE)
    size_mb = out.stat().st_size / 1024 / 1024
    print(f"完成：{out}（{size_mb:.0f} MB）")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="wxhook 发布打包")
    parser.add_argument("--skip-tool", action="store_true", help="跳过 PyInstaller（工具 exe 没变时）")
    parser.add_argument("--skip-client", action="store_true", help="跳过 electron-builder（界面没变时）")
    parser.add_argument("--skip-zip", action="store_true", help="只构建，不组装 zip")
    args = parser.parse_args()

    if not VENV_PYTHON.is_file():
        raise SystemExit(f"找不到虚拟环境 Python：{VENV_PYTHON}（先按 README 建好 .venv）")

    if not args.skip_tool:
        build_tool()
    if not args.skip_client:
        build_client()
    if not args.skip_zip:
        build_zip()
    return 0


if __name__ == "__main__":
    sys.exit(main())
