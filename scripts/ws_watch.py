# -*- coding: utf-8 -*-
"""ws_watch.py — 连接 wxhook 服务的 WebSocket，把推送的实时消息逐行打印（用于现场验证）。

用法: python scripts/ws_watch.py [host:port]        （默认 127.0.0.1:8765）
"""
import asyncio
import json
import sys
import time


def brief(d: dict) -> dict:
    """只保留看效果需要的字段，长文本截断。"""
    out = {k: d.get(k) for k in ("direction", "is_group", "username", "sender", "kind", "type", "subtype", "text", "at_users", "at_me", "svrid", "status") if d.get(k) not in (None, "", [], False, 0)}
    out["text"] = (d.get("text") or "")[:60]
    if d.get("quote"):
        out["quote"] = {k: (v[:40] if isinstance(v, str) else v) for k, v in d["quote"].items() if v}
    if d.get("image"):
        out["image"] = {k: (v[:24] + "…" if isinstance(v, str) and len(v) > 24 else v) for k, v in d["image"].items() if v}
    if d.get("file"):
        out["file"] = {k: (v[:24] + "…" if isinstance(v, str) and len(v) > 24 else v) for k, v in d["file"].items() if v}
    out["wall"] = time.strftime("%H:%M:%S")
    return out


async def main(uri: str) -> None:
    import websockets
    async for ws in websockets.connect(uri):
        try:
            async for raw in ws:
                try:
                    d = json.loads(raw)
                except ValueError:
                    print(raw, flush=True)
                    continue
                print(json.dumps(brief(d), ensure_ascii=False), flush=True)
        except Exception as e:  # noqa: BLE001
            print("ws error: %r, reconnecting..." % (e,), flush=True)
            await asyncio.sleep(1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    target = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:8765"
    asyncio.run(main("ws://" + target + "/ws/messages"))
