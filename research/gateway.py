# -*- coding: utf-8 -*-
"""gateway.py — 把代理脚本注入到微信主进程并常驻运行：捕获数据库密钥（实时校验归属）、
记录追踪事件（logs/gateway_trace.jsonl）、执行控制命令文件里的 RPC（logs/gateway_cmd.jsonl，只能追加）。

用法: python research/gateway.py attach:<pid> [秒数]
      （也可以传 exe 路径用 spawn 方式启动，但 4.1.12.55 上 spawn 会在登录后约 20 秒被静默退出，不要用）
代理脚本默认 research/gateway.js，可用环境变量 WXHOOK_JS 换成 research/ 下的其它脚本（如 livetrace.js）。
控制命令: 每行 {"cmd": "rpc", "fn": "...", "args": {...}}；结果追加到 logs/gateway_result.jsonl。
"""
import json
import os
import sys
import time

import frida

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from wxhook import db as dbmod  # noqa: E402

DEFAULT_EXE = os.path.join(ROOT, "backup", "Weixin_4.1.12.55", "Weixin.exe")
STORAGE = os.environ.get("WXHOOK_STORAGE",
                                  r"D:\xwechat_files\wxid_example_5969\db_storage")
LOGS = os.path.join(ROOT, "logs")
MAP = os.path.join(LOGS, "dbkeys_map.json")
CMD = os.path.join(LOGS, "gateway_cmd.jsonl")
LF = bytes([10])


def load_dbs():
    import glob
    dbs = []
    for p in sorted(glob.glob(os.path.join(STORAGE, "**", "*.db"), recursive=True)):
        try:
            with open(p, "rb") as f:
                page1 = f.read(4096)
            if len(page1) == 4096:
                dbs.append((os.path.relpath(p, STORAGE), page1))
        except OSError:
            pass
    return dbs


def main():
    exe = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_EXE
    secs = int(sys.argv[2]) if len(sys.argv) > 2 else 86400
    dbs = load_dbs()
    keymap = {}
    if os.path.exists(MAP):
        with open(MAP, encoding="utf-8") as f:
            keymap = json.load(f)
    solved = {k for k, v in keymap.items() if v.get("key")}
    trace = open(os.path.join(LOGS, "gateway_trace.jsonl"), "a", encoding="utf-8")
    events = open(os.path.join(LOGS, "gateway_events.jsonl"), "a", encoding="utf-8")
    state = {"dead": False}

    def on_detached(reason, crash):
        # 微信退出/崩溃：记一笔并结束轮询（否则会一直挂着等命令）
        state["dead"] = True
        print("[%s] DETACHED reason=%s crash=%s" % (time.strftime("%H:%M:%S"), reason, crash), flush=True)
        with open(os.path.join(LOGS, "gateway_status.txt"), "a", encoding="utf-8") as f:
            f.write("%s detached reason=%s crash=%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), reason, crash))

    device = frida.get_local_device()
    if exe.startswith("attach:"):
        # attach 模式：微信已由普通方式启动并登录（spawn 模式会在登录后约 20 秒被静默退出，不要用）
        pid = int(exe.split(":", 1)[1])
        session = device.attach(pid)
        print("attached pid=%d" % pid, flush=True)
    else:
        pid = device.spawn([exe], cwd=os.path.dirname(exe))
        print("spawned pid=%d exe=%s" % (pid, exe), flush=True)
        session = device.attach(pid)
    session.on("detached", on_detached)
    with open(os.path.join(ROOT, "research", os.environ.get("WXHOOK_JS", "gateway.js")), encoding="utf-8") as f:
        script = session.create_script(f.read())
    state.update({"keys": 0, "traces": 0, "pid": pid})

    def on_message(msg, data):
        if msg.get("type") != "send":
            print("message:", msg, flush=True)
            return
        p = msg["payload"]
        wall = time.strftime("%H:%M:%S")
        if p.get("t") == "key":
            state["keys"] += 1
            kb = bytes.fromhex(p["key"])
            for rel, page1 in dbs:
                if rel in solved:
                    continue
                if dbmod.verify_key(page1, kb):
                    solved.add(rel)
                    keymap[rel] = dict(key=p["key"], src=p.get("src"), ts=wall)
                    with open(MAP, "w", encoding="utf-8") as f:
                        json.dump(keymap, f, indent=2)
                    print("[%s] KEY %s %s" % (wall, rel, p["key"]), flush=True)
            return
        if p.get("t") == "msg":
            # 消息事件（发送捕获 / 接收捕获）：单独一份文件，供 client.iter_events 读取
            events.write(json.dumps(p, ensure_ascii=False) + "\n")
            events.flush()
            return
        if p.get("t") == "trace":
            state["traces"] += 1
            p["wall"] = wall
            trace.write(json.dumps(p, ensure_ascii=False) + "\n")
            trace.flush()
            if state["traces"] % 50 == 1:
                print("[%s] traces=%d keys=%d solved=%d/%d" % (wall, state["traces"], state["keys"], len(solved), len(dbs)), flush=True)
            return
        print("[%s] %s" % (wall, p), flush=True)

    script.on("message", on_message)
    script.load()
    if not exe.startswith("attach:"):
        device.resume(pid)
    with open(os.path.join(LOGS, "gateway.pid"), "w") as f:
        f.write(str(pid))
    print("resumed; waiting for hooks...", flush=True)
    pos = os.path.getsize(CMD) if os.path.exists(CMD) else 0
    t0 = time.time()
    while time.time() - t0 < secs and not state["dead"]:
        time.sleep(0.05)
        if os.path.exists(CMD) and os.path.getsize(CMD) > pos:
            # 按字节读、只处理以 LF 结尾的完整行（文本模式下的 CRLF 换算与半行都会让位置错位）
            with open(CMD, "rb") as f:
                f.seek(pos)
                chunk = f.read()
            cut = chunk.rfind(LF) + 1
            if cut <= 0:
                continue
            pos += cut
            for raw in chunk[:cut].split(LF):
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    cmd = json.loads(line)
                    if cmd.get("cmd") == "eval":
                        r = script.exports_sync.eval_code(cmd["code"]) if hasattr(script.exports_sync, "eval_code") else "no eval export"
                    elif cmd.get("cmd") == "rpc":
                        fn = getattr(script.exports_sync, cmd["fn"])
                        r = fn(cmd.get("args") or {})
                    else:
                        r = "unknown cmd"
                    res = {"ok": True, "result": r}
                except Exception as e:  # noqa: BLE001
                    res = {"ok": False, "error": str(e)}
                with open(os.path.join(LOGS, "gateway_result.jsonl"), "a", encoding="utf-8") as f:
                    f.write(json.dumps(res, ensure_ascii=False, default=str) + "\n")
    if not state["dead"]:
        session.detach()
    trace.close()
    events.close()


if __name__ == "__main__":
    main()
