# -*- coding: utf-8 -*-
"""image_save.py — 把一条图片消息（会话 + svrid）解密保存成普通图片，打印本地路径。

用法: python scripts/image_save.py <to> <svrid> [best|hd|mid|thumb|all] [--wait 30] [--out 目录] [--open]
      --wait N   消息还没写进解密副本 / 图片还没下载时最多等 N 秒
      --out DIR  保存到指定目录（文件名 <svrid>_<变体>.<扩展名>）
      --open     保存后用系统默认程序打开（方便肉眼核对）
      --dump     直接解密一个 .dat 文件：python scripts/image_save.py --dump <文件.dat> [输出目录]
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
    ap.add_argument("to", nargs="?")
    ap.add_argument("svrid", nargs="?")
    ap.add_argument("variant", nargs="?", default="best")
    ap.add_argument("--wait", type=float, default=0.0)
    ap.add_argument("--out", metavar="DIR", help="保存到指定目录（默认 images/<会话>/）")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--dump", nargs="+", metavar="DAT")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    from wxhook.client import GatewayClient
    from wxhook.images import ImageError, ImageStore

    if a.dump:
        c = GatewayClient(ROOT, STORAGE_ROOT)
        store = ImageStore(ROOT, client=c, out_dir=(a.dump[1] if len(a.dump) > 1 else os.path.join(ROOT, "images", "_dump")))
        for p in a.dump[:1] + [x for x in a.dump[1:] if x.lower().endswith(".dat")]:
            data, ext = store.decrypt_file(p)
            os.makedirs(store.out_dir, exist_ok=True)
            out = os.path.join(store.out_dir, os.path.basename(p)[:-4] + "." + ext)
            with open(out, "wb") as f:
                f.write(data)
            print("%s (%d bytes) -> %s" % (os.path.basename(p), len(data), out))
        return
    if not a.to or not a.svrid:
        ap.error("需要 <to> <svrid>，或用 --dump <文件.dat>")
    c = GatewayClient(ROOT, STORAGE_ROOT)
    try:
        for i in c.save_image(a.to, a.svrid, a.variant, wait=a.wait, out_dir=a.out):
            print("%-5s %-5s %8d bytes  %s" % (i["variant"], i["format"], i["size"], i["path"]))
            if a.open:
                os.startfile(i["path"])   # noqa: S606
    except ImageError as e:
        print("failed:", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
