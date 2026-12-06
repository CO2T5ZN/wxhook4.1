# -*- coding: utf-8 -*-
"""gateway.py — 把代理脚本注入到微信主进程并常驻运行：捕获数据库密钥（实时校验归属）、
记录追踪事件（logs/gateway_trace.jsonl）、执行控制命令文件里的 RPC（logs/gateway_cmd.jsonl，只能追加）。

用法: python research/gateway.py [目标] [秒数] [--exe 路径] [--no-restart]
  目标省略 / auto / attach:auto  自动感知微信主进程 PID；没运行则拉起并组件句柄点击登录，再 attach
  attach:<pid>                   直接 attach 指定 PID
  <Weixin.exe 路径>              用该路径拉起微信（绿色版；也可用 --exe 或环境变量 WXHOOK_EXE）
  秒数                           主循环存活秒数，默认 86400；传 0 表示一直运行
  --no-restart                   没有可用密钥时不杀微信重启：打印 NEED_KEY 行并以退出码 3 结束，
                                 交给桌面客户端征得用户同意后再不带这个参数重启本脚本
数据目录默认从注册表 / 微信配置读取，读不到会抛异常引导设置 WXHOOK_STORAGE（见 wxhook.wxenv）。
密钥按 wxid 缓存在 logs/keys/<wxid>/：启动时校验仍能解密就直接复用；无可用密钥时杀掉微信、重新登录捕获（先装 hook 再点登录）。
（不要用 Frida spawn：4.1.12.55 上 spawn 会在登录后约 20 秒被静默退出，本脚本一律普通启动 + attach。）
代理脚本默认 research/gateway.js，可用环境变量 WXHOOK_JS 换成 research/ 下的其它脚本（如 livetrace.js）。
控制命令: 每行 {"cmd": "rpc", "fn": "...", "args": {...}}；结果追加到 logs/gateway_result.jsonl。
标准输出里的进度行（客户端据此显示实时状态）：NEED_KEY / 无可用密钥缓存 / STEP closed|launched|waiting-login|login /
attached pid= / KEY / SOLVED n/m / DETACHED。
"""
import json
import os
import sys
import time
from pathlib import Path

import frida

# 数据目录（logs/）：开发时是仓库根；打包成 exe 后由客户端以 WXHOOK_APP_DIR 传入
ROOT = os.environ.get("WXHOOK_APP_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from wxhook import db as dbmod  # noqa: E402
from wxhook import keys as keysmod  # noqa: E402
from wxhook import wxenv  # noqa: E402

LOGS = os.path.join(ROOT, "logs")
CMD = os.path.join(LOGS, "gateway_cmd.jsonl")
LF = bytes([10])


def _parse_args(argv):
    exe = None
    if "--exe" in argv:
        i = argv.index("--exe")
        if i + 1 >= len(argv):
            raise SystemExit("--exe 需要一个路径参数")
        exe = argv[i + 1]
        del argv[i:i + 2]
    no_restart = "--no-restart" in argv
    argv = [a for a in argv if a != "--no-restart"]
    target = argv[0] if argv else "auto"
    secs = int(argv[1]) if len(argv) > 1 else 86400
    return target, secs, exe, no_restart


def _resolve_pid(target, exe):
    """attach:<pid> 直接用；其余（auto / launch / exe 路径）自动感知，没运行则拉起并登录。"""
    if target.startswith("attach:"):
        spec = target.split(":", 1)[1]
        if spec and spec != "auto":
            return int(spec)
        return wxenv.ensure_running(exe)
    if target in ("auto", "launch"):
        return wxenv.ensure_running(exe)
    return wxenv.ensure_running(target)   # 当作 Weixin.exe 路径


def _launch_exe(target, exe):
    if target not in ("auto", "launch") and not target.startswith("attach:"):
        return target          # 当作 Weixin.exe 路径（绿色版）
    return exe


def main():
    target, secs, exe, no_restart = _parse_args(sys.argv[1:])
    storage = wxenv.storage_root()
    wxid = wxenv.wxid_of(storage)
    dbs = keysmod.load_db_pages(storage)
    db_pages = dict(dbs)
    # 按 wxid 缓存的密钥，校验仍能解密则直接复用；首次从旧位置 logs/dbkeys_map.json 迁移
    keymap, note = keysmod.load_valid_keys(ROOT, wxid, db_pages)
    if note:
        print(note, flush=True)
    map_path = os.path.join(dbmod.keys_dir(ROOT, wxid), "dbkeys_map.json")   # 捕获到新密钥时回写这里
    solved = set(keymap)
    need_capture = not solved        # 没有可用密钥 -> 杀微信重新登录捕获

    os.makedirs(LOGS, exist_ok=True)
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
    login_after_load = False
    if target.startswith("attach:") and target.split(":", 1)[1] not in ("", "auto"):
        pid = int(target.split(":", 1)[1])      # 显式指定 PID：尊重用户，不杀进程/重登
    elif need_capture:
        if no_restart:
            # 不动微信：报完状态就退出，由桌面客户端征得用户同意后再不带 --no-restart 重启本脚本
            print("[%s] NEED_KEY wxid=%s solved=0/%d" % (time.strftime("%H:%M:%S"), wxid, len(dbs)), flush=True)
            raise SystemExit(3)
        # 无可用密钥：杀掉微信 -> 拉起 -> 先 attach 装 hook -> 再点登录（密钥在登录瞬间派生，必须先装好 hook）
        print("[%s] wxid=%s 无可用密钥缓存：杀掉微信并重新登录以捕获密钥" % (time.strftime("%H:%M:%S"), wxid), flush=True)
        wxenv.kill_weixin()
        print("[%s] STEP closed" % time.strftime("%H:%M:%S"), flush=True)
        wxenv.launch(_launch_exe(target, exe))
        pid = wxenv.wait_main_ready(30)
        if pid is None:
            raise SystemExit("微信拉起后未检测到主进程（Weixin.dll 未加载）")
        print("[%s] STEP launched pid=%d" % (time.strftime("%H:%M:%S"), pid), flush=True)
        login_after_load = True
    else:
        pid = _resolve_pid(target, exe)         # 有缓存密钥：正常感知/拉起，不杀进程

    session = device.attach(pid)
    print("attached pid=%d storage=%s keys=%d/%d" % (pid, storage, len(solved), len(dbs)), flush=True)
    session.on("detached", on_detached)
        # 打包成 exe 后 gateway.js 在捆绑目录里（_MEIPASS），开发时在 ROOT/research 下；WXHOOK_JS 始终可以覆盖
    js_path = os.environ.get("WXHOOK_JS") or (
        os.path.join(getattr(sys, "_MEIPASS", ""), "research", "gateway.js")
        if getattr(sys, "frozen", False)
        else os.path.join(ROOT, "research", os.environ.get("WXHOOK_JS", "gateway.js"))
    )
    with open(js_path, encoding="utf-8") as f:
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
                    Path(map_path).write_text(json.dumps(keymap, indent=2), encoding="utf-8")
                    print("[%s] KEY %s %s" % (wall, rel, p["key"]), flush=True)
                    # 已解出 / 总数：给桌面客户端做"捕获进度"的实时反馈
                    print("[%s] SOLVED %d/%d" % (wall, len(solved), len(dbs)), flush=True)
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
    if login_after_load:
        print("[%s] STEP waiting-login pid=%d" % (time.strftime("%H:%M:%S"), pid), flush=True)
        logged_in = bool(wxenv.click_login(pid, timeout=90))
        # ok=False：90 秒内没检测到登录窗口消失。hook 已装好，用户之后完成登录密钥照样会捕获，不用重试
        print("[%s] STEP login ok=%s" % (time.strftime("%H:%M:%S"), logged_in), flush=True)
    Path(LOGS, "gateway.pid").write_text(str(pid))
    print("loaded; waiting for hooks...", flush=True)
    pos = os.path.getsize(CMD) if os.path.exists(CMD) else 0
    t0 = time.time()
    while (secs <= 0 or time.time() - t0 < secs) and not state["dead"]:   # secs=0：一直运行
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
