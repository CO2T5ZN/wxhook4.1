# -*- coding: utf-8 -*-
"""rpc.py — 调试用：直接给网关代理发一条命令（经 logs/gateway_cmd.jsonl），打印结果。

用法:
  python scripts/rpc.py eval "<js 表达式>"        代理需导出 evalCode（只有调试探针才有）
  python scripts/rpc.py evalfile <js 文件>
  python scripts/rpc.py call <fn> '<json 参数>'
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from wxhook.client import GatewayClient  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORAGE = os.environ.get("WXHOOK_STORAGE",
                                 r"D:\xwechat_files\wxid_example_5969\db_storage")


def main():
    c = GatewayClient(ROOT, STORAGE)
    if len(sys.argv) >= 3 and sys.argv[1] in ("eval", "evalfile"):
        code = open(sys.argv[2], encoding="utf-8").read() if sys.argv[1] == "evalfile" else sys.argv[2]
        r = c.raw({"cmd": "eval", "code": code}, timeout=30)
    elif len(sys.argv) >= 2 and sys.argv[1] == "call":
        args = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        r = c.call(sys.argv[2], args, timeout=30)
    else:
        print(__doc__)
        return
    print(json.dumps(r, ensure_ascii=False, indent=1)[:6000])


if __name__ == "__main__":
    main()
