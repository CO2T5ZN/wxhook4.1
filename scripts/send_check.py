# -*- coding: utf-8 -*-
"""send_check.py — 发一条测试消息（文本 / 文件 / 图片 / 引用回复）并核对：网关 hook 捕获的事件 + 解密后的数据库新行。

用法: python scripts/send_check.py text|file|image <to> <文本|本地路径> [--wait 6]
      python scripts/send_check.py quote <to> <回复正文> <被引用消息的 svrid> [--wait 6]
只打印目标会话的消息，避免把其它会话的内容带出来。
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORAGE_ROOT = os.environ.get("WXHOOK_STORAGE",
                                 r"D:\xwechat_files\wxid_example_5969\db_storage")
sys.path.insert(0, ROOT)


def brief(d: dict, n: int = 260) -> dict:
    out = {}
    for k, v in d.items():
        if v in (None, "", 0, "0", [], {}):
            continue
        s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
        out[k] = s if len(s) <= n else s[:n] + "…"
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["text", "file", "image", "quote"])
    ap.add_argument("to")
    ap.add_argument("arg")
    ap.add_argument("svrid", nargs="?", default="")      # 仅 quote：被引用消息的服务器 ID（从本地库查原文）
    ap.add_argument("--wait", type=float, default=6.0)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    from wxhook import db as dbmod
    from wxhook.client import GatewayClient
    from wxhook.messages import MessageStore

    c = GatewayClient(ROOT, STORAGE_ROOT)
    ms = MessageStore(STORAGE_ROOT, dbmod.load_keys(os.path.join(ROOT, "logs", "dbkeys.json")))
    before_id = ms.max_local_id(a.to)
    ev_pos = os.path.getsize(c.events_path)
    if a.kind == "text":
        r = c.send_text(a.to, a.arg)
    elif a.kind == "file":
        r = c.send_file(a.to, a.arg)
    elif a.kind == "quote":
        if not a.svrid:
            ap.error("quote 需要被引用消息的 svrid")
        r = c.send_quote(a.to, a.arg, a.svrid)
    else:
        r = c.send_image(a.to, a.arg)
    print("send ->", r)
    time.sleep(a.wait)
    with open(c.events_path, encoding="utf-8") as f:
        f.seek(ev_pos)
        for ln in f.read().splitlines():
            try:
                ev = json.loads(ln)
            except ValueError:
                continue
            if ev.get("t") != "msg" or (ev.get("msg") or {}).get("talker") != a.to:
                continue
            print("hook:", json.dumps(brief(ev["msg"]), ensure_ascii=False))
    ms.refresh()
    rows = ms.rows(a.to, before_id, 10)
    if not rows:
        print("db  : (no new rows for %s)" % a.to)
    for row in rows:
        pm = ms.parse(a.to, row, c.self_wxid).to_dict()
        vals = {str(x)[:200] for x in row if isinstance(x, int)}
        print("db  : ints=%s  %s" % (sorted(vals), json.dumps(brief(pm, 160), ensure_ascii=False)))


if __name__ == "__main__":
    main()
