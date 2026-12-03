# -*- coding: utf-8 -*-
"""media_check.py — 只构造、不发送：按 kind 建一个消息对象（文件 / 图片 / 文本）并读回，逐字段打印。

用法: python scripts/media_check.py file|image|text <path|text> [to=filehelper]
走网关 RPC sendobj(dry=True) + readmem，不触发 send_message。
"""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORAGE_ROOT = os.environ.get("WXHOOK_STORAGE",
                                 r"D:\xwechat_files\wxid_example_5969\db_storage")
sys.path.insert(0, ROOT)

VT = {"89a6fc8": "Message(基类/文件)", "89a6e38": "TextMessage", "8c2bd28": "ImageMessage"}
SIZES = {"file": 0x758, "image": 0x7E8, "text": 0x798}


def main():
    kind, arg = sys.argv[1], sys.argv[2]
    to = sys.argv[3] if len(sys.argv) > 3 else "filehelper"
    sys.stdout.reconfigure(encoding="utf-8")
    from wxhook.client import GatewayClient

    c = GatewayClient(ROOT, STORAGE_ROOT)
    base = int(c.call("base"), 16)
    opts = {"kind": kind, "to": to, "dry": True}
    if kind == "text":
        opts["text"] = arg
    else:
        opts.update(path=os.path.abspath(arg), size=os.path.getsize(arg))
    r = c.call("sendobj", opts)
    obj, ctrl = int(r["obj"], 16), int(r["ctrl"], 16)
    size = SIZES[kind]

    def rd(addr, n):
        return bytes.fromhex(c.call("readmem", {"addr": hex(addr), "n": n}))

    def rstr(b, off, wide=False):
        unit = 2 if wide else 1
        ln, cap = struct.unpack_from("<QQ", b, off + 16)
        inline_cap = 7 if wide else 0xF
        if ln > 65536 or cap < ln:
            return "<bad string header len=%d cap=%d>" % (ln, cap)
        if cap == inline_cap:
            raw = b[off:off + ln * unit]
        else:
            p = struct.unpack_from("<Q", b, off)[0]
            raw = rd(p, (ln + 1) * unit)[:ln * unit]
        return raw.decode("utf-16le" if wide else "utf-8", "replace") + "  (len=%d cap=%d%s)" % (ln, cap, "" if cap == inline_cap else " heap")

    b = rd(ctrl, size + 0x10)
    o = 0x10  # 对象相对控制块的偏移
    vt = struct.unpack_from("<Q", b, o)[0] - base
    print("ctrl=%#x obj=%#x  vtable=%#x -> %s" % (ctrl, obj, vt, VT.get("%x" % vt, "?")))
    print("  +0x08 weak_this = {%#x, %#x}" % struct.unpack_from("<QQ", b, o + 8))
    print("  +0xB0 talker    = %s" % rstr(b, o + 0xB0))
    print("  +0x118 type/sub = %d / %d" % struct.unpack_from("<II", b, o + 0x118))
    if kind != "text":
        print("  +0x120 path(w)  = %s" % rstr(b, o + 0x120, wide=True))
        print("  +0x1A8 name     = %s" % rstr(b, o + 0x1A8))
        print("  +0x1C8 size     = %d" % struct.unpack_from("<Q", b, o + 0x1C8)[0])
        print("  +0xD0  flag     = %d" % struct.unpack_from("<Q", b, o + 0xD0)[0])
    else:
        print("  +0x758 content  = %s" % rstr(b, o + 0x758))
    print("  +0x6F8 guid     = %s" % rstr(b, o + 0x6F8))
    print("  list=%s params=%s" % (r["list"], r["params"]))


if __name__ == "__main__":
    main()
