# -*- coding: utf-8 -*-
"""file_save.py — 把一条文件消息（会话 + svrid）已下载的缓存文件拷贝到指定目录，打印本地路径。

用法: python scripts/file_save.py <to> <svrid> [--out 目录] [--wait 30]
      文件只有在界面点过下载（或命中微信自动下载设置）后才在缓存里；没下载会明确报错。
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORAGE_ROOT = os.environ.get("WXHOOK_STORAGE",
                                 r"D:\xwechat_files\wxid_example_5969\db_storage")
sys.path.insert(0, ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("to")
    ap.add_argument("svrid")
    ap.add_argument("--out", metavar="DIR", help="保存到指定目录（默认 files/<会话>/）")
    ap.add_argument("--wait", type=float, default=0.0)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    from wxhook.client import GatewayClient
    from wxhook.files import FileError
    c = GatewayClient(ROOT, STORAGE_ROOT)
    try:
        r = c.fetch_file(a.to, a.svrid, out_dir=a.out, wait=a.wait)
        print("%8d bytes  %s" % (r["size"], r["path"]))
    except FileError as e:
        print("failed:", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
