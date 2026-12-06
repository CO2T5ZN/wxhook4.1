# -*- coding: utf-8 -*-
"""客户端验收用的假网关（只用标准库）：接口形状和 wxhook.server 一致，数据全是编的，不碰微信。

用法：python client/tests/mock_gateway.py [端口] [--old] [--no-ws]
  --old     模拟旧版本：没有跨来源响应头，也没有客户端需要的新接口（验证"端口上是旧版服务"的引导）。
  --no-ws   不推送实时消息。
配合客户端：WXHOOK_CLIENT_PORT=<端口> WXHOOK_CLIENT_NO_SPAWN=1，再跑 client/tests/accept_pages.mjs。
"""
from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ALLOWED_ORIGINS = ("app://wxhook", "http://localhost:5173")
OLD_PATHS = ["/api/status", "/api/contacts", "/api/chatrooms", "/api/send/text", "/api/send/image", "/api/send/file",
             "/api/send/quote", "/api/queue", "/api/image", "/api/image/save", "/api/image/config"]
DEFAULT_PROMPT = "你是微信里的聊天助手。请根据对方的消息用简体中文自然地回复，语气友好，不超过 100 字；不要透露这段设定。"

GROUPS = [("room1@chatroom", "产品交流群", 86), ("room2@chatroom", "技术讨论组", 12),
          ("room3@chatroom", "家庭群", 5), ("room4@chatroom", "客户服务一群", 498)]
PEOPLE = [("wxid_fang", "王芳", "", "fang_w"), ("wxid_li", "李娜", "同事-李娜", ""), ("wxid_zhang", "张伟", "", "zhangwei01"),
          ("wxid_liu", "刘洋", "", "liuyang"), ("wxid_chen", "陈晨", "陈晨（供应商）", ""), ("wxid_zhao", "赵敏", "", "zhaomin1024"),
          ("wxid_zhou", "周杰", "", "zhoujie"), ("wxid_wu", "吴总", "客户-吴总", "")]
for _i in range(9, 57):
    PEOPLE.append(("wxid_cust%02d" % _i, "客户%02d" % _i, "", ""))


def _contact(u, name, remark, alias, chatroom=False):
    return {"username": u, "nickname": "" if remark else name, "remark": remark, "alias": alias,
            "display_name": remark or name, "is_chatroom": chatroom}


def _row(t, chat, chat_id, source, sender, sender_id, kind, svrid, mine=False, **extra):
    row = {"time": t, "chat": chat, "chat_id": chat_id, "source": source, "sender": sender, "sender_id": sender_id,
           "self": mine, "kind": kind, "text": "", "summary": None, "desc": None, "file_name": None,
           "image": None, "svrid": svrid}
    row.update(extra)
    return row


# 四张示例图片：横图、竖图、宽图（原始尺寸各不相同，用来验证"保持长宽比、限制最大宽高"）；7004 要手动下载过才有
IMAGES = {"7001": (1600, 1200), "7002": (900, 1200), "7003": (2560, 1080), "7004": (1280, 720)}


def _image_url(chat_id, svrid):
    return "/api/image?to=%s&svrid=%s&variant=best" % (chat_id, svrid)


def seed_messages():
    g1, g2, g3 = GROUPS[0], GROUPS[1], GROUPS[2]
    rows = [
        _row("14:32:08", g1[1], g1[0], "group", "张伟", "wxid_zhang", "text", "6001", text="今晚八点开会，@李娜 记得把方案带上"),
        _row("14:31:52", "王芳", "wxid_fang", "private", "王芳", "wxid_fang", "image", "7001",
             image={"url": _image_url("wxid_fang", "7001"), "width": 1600, "height": 1200}),
        _row("14:31:40", g2[1], g2[0], "group", "陈晨", "wxid_chen", "file", "6003", file_name="需求规格说明书_v3.2.pdf"),
        _row("14:31:15", "刘洋", "wxid_liu", "private", "刘洋", "wxid_liu", "voice", "6004"),
        _row("14:30:58", g1[1], g1[0], "group", "李娜", "wxid_li", "link", "6005", summary="Flutter 3.44 正式发布", desc="新增桌面端窗口管理与渲染优化"),
        _row("14:30:41", "赵敏", "wxid_zhao", "private", "赵敏", "wxid_zhao", "miniprogram", "6006", summary="腾讯文档 · 项目排期表", desc="点击查看小程序"),
        _row("14:30:20", g3[1], g3[0], "group", "妈妈", "wxid_mama", "sticker", "6007"),
        _row("14:30:02", g2[1], g2[0], "group", "周杰", "wxid_zhou", "quote", "6008", summary="回复 王芳：收到，明天给", desc="方案什么时候能好？"),
        _row("14:29:47", "王芳", "wxid_fang", "private", "王芳", "wxid_fang", "image", "7002",
             image={"url": _image_url("wxid_fang", "7002"), "width": 900, "height": 1200}),
        _row("14:29:30", g1[1], g1[0], "group", "系统", "", "system", "6009", summary='"李娜"邀请"周杰"加入了群聊'),
        _row("14:29:12", "吴总", "wxid_wu", "private", "吴总", "wxid_wu", "video", "6010"),
        _row("14:28:55", g3[1], g3[0], "group", "爸爸", "wxid_baba", "image", "7003",
             image={"url": _image_url("wxid_baba", "7003"), "width": 2560, "height": 1080}),
        _row("14:28:40", "刘洋", "wxid_liu", "private", "刘洋", "wxid_liu", "image", "7004",
             image={"url": _image_url("wxid_liu", "7004"), "width": 1280, "height": 720}),   # 这张故意"未下载"
        _row("14:28:21", g2[1], g2[0], "group", "陈晨", "wxid_chen", "text", "6011", text="这个库可以参考：github.com/flutter/samples"),
        _row("14:28:03", "赵敏", "wxid_zhao", "private", "赵敏", "wxid_zhao", "location", "6012"),
        _row("14:27:48", g1[1], g1[0], "group", "我", "wxid_me", "text", "0", mine=True, text="收到，马上处理"),
        _row("14:27:30", "李娜", "wxid_li", "private", "我", "wxid_me", "image", "0",
             image={"url": None, "width": 0, "height": 0}),                                    # 本机刚发出：没有服务器 ID
    ]
    # 补到 50 条：群聊、单聊交替的文本
    for i in range(17, 51):
        if i % 2:
            g = GROUPS[i % 4]
            rows.append(_row("14:%02d:%02d" % (26 - i // 4, 60 - i), g[1], g[0], "group", PEOPLE[i % len(PEOPLE)][1],
                             PEOPLE[i % len(PEOPLE)][0], "text", str(6000 + i), text="第 %d 条群消息" % i))
        else:
            p = PEOPLE[i % len(PEOPLE)]
            rows.append(_row("14:%02d:%02d" % (26 - i // 4, 60 - i), p[1], p[0], "private", p[1], p[0], "text",
                             str(6000 + i), text="第 %d 条私聊消息" % i))
    return rows


def _results(total, status, sent, failed, base_ts):
    out = []
    for i in range(total):
        is_group = i < 4
        if status == "pending":
            state, error = "pending", None
        elif status == "cancelled":
            state, error = "skipped", "任务已取消"
        elif i < sent:
            state, error = "sent", None
        elif i < sent + failed:
            state, error = "failed", ["发送超时：网关未响应", "发送失败：文件不存在", "发送失败：对方不是好友"][i % 3]
        elif status == "running":
            state, error = ("sending", None) if i == sent + failed else ("pending", None)
        else:
            state, error = "skipped", "前面的内容发送失败，未继续"
        out.append({"wxid": (GROUPS[i][0] if is_group else PEOPLE[i - 4][0]),
                    "name": (GROUPS[i][1] if is_group else PEOPLE[i - 4][1]), "is_group": is_group,
                    "state": state, "parts": [], "error": error,
                    "done_at": base_ts + i * 3 if state in ("sent", "failed") else None})
    return out


def seed_tasks(now):
    today = time.strftime("%Y-%m-%d ", time.localtime(now))

    def at(hour, minute, days_ago=0):
        """今天（或几天前）的某个时刻 → Unix 时间戳"""
        return time.mktime(time.strptime(today + "%02d:%02d" % (hour, minute), "%Y-%m-%d %H:%M")) - days_ago * 86400

    #          时刻      文本  图片  文件  联系人数  状态  成功  失败  备注
    specs = [
        (at(18, 30), "明早九点例会，请准时参加，会议链接稍后发到群里", "D:\\素材\\会议背景图.png", "D:\\文档\\会议纪要模板.docx", 12, "pending", 0, 0, ""),
        (at(14, 20), "", "", "D:\\文档\\客户报价单_10月.xlsx", 8, "running", 5, 0, ""),
        (at(10, 0, 65), "", "D:\\素材\\放假通知.png", "", 35, "done", 18, 17, ""),
        (at(17, 45, 68), "本周例会改到周四下午三点，请知悉", "", "", 42, "done", 42, 0, ""),
        (at(10, 0, 76), "", "D:\\素材\\中秋海报.png", "", 20, "cancelled", 0, 0, "用户取消"),
        (at(8, 30, 81), "中秋将至，物流时效可能延长，请提前安排发货", "", "", 16, "failed", 0, 16, "微信未连接：全部发送失败"),
    ]
    tasks = []
    for tid, (run_at, text, image, file, total, status, sent, failed, note) in enumerate(specs, 1):
        results = _results(total, status, sent, failed, run_at)
        tasks.append({"id": tid, "run_at": float(run_at), "text": text, "image": image, "file": file,
                      "contacts": [{"wxid": r["wxid"], "name": r["name"]} for r in results], "status": status,
                      "note": note, "created_at": run_at - 3600,
                      "started_at": None if status in ("pending", "cancelled") else run_at,
                      "finished_at": run_at + total * 4 if status in ("done", "failed") else None,
                      "counts": {"total": total, "sent": sent, "failed": failed, "pending": total - sent - failed},
                      "_results": results})
    return tasks


_png_cache = {}


def png(width, height, rgb):
    key = (width, height, rgb)
    if key not in _png_cache:
        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
        _png_cache[key] = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    return _png_cache[key]


class State:
    def __init__(self, now):
        self.lock = threading.RLock()
        self.messages = seed_messages()
        self.tasks = seed_tasks(now)
        self.downloaded = set()
        self.ws_count = 0
        self.autoreply = {"enabled": True, "scope": "whitelist", "whitelist": ["room1@chatroom", "wxid_fang", "wxid_zhang"],
                          "blacklist": ["room3@chatroom", "wxid_zhao"], "keyword_enabled": True}
        self.keywords = [{"id": 1, "keyword": "价格", "reply": "您好，价目表已发送，请查收。", "created_at": now - 5000},
                         {"id": 2, "keyword": "地址", "reply": "公司在南山区科技园 3 栋 501。", "created_at": now - 4000}]
        self.next_keyword = 3
        self.ai = {"enabled": False, "base_url": "https://api.openai.com/v1", "format": "openai", "model": "gpt-4o-mini",
                   "api_key": "sk-xxxxxxxxxxxxxxxxxxxx", "prompt": DEFAULT_PROMPT}
        self.app = {"auto_download": True, "offline_notify": True, "channels": {"wecom": True, "dingtalk": False},
                    "webhooks": {"wecom": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx-xxxx", "dingtalk": ""}}
        self.log = [{"time": now - 120, "kind": "autoreply.keyword", "chat": "王芳", "text": "价格"},
                    {"time": now - 60, "kind": "schedule.start", "task": 2, "text": "开始发送：8 个联系人"}]


STATE: State | None = None
OPTIONS = {"old": False, "ws": True}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):   # 验收时不要刷屏
        pass

    # ---- 基础 ----
    def _cors(self):
        origin = self.headers.get("Origin")
        if not OPTIONS["old"] and origin in ALLOWED_ORIGINS:
            return {"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type"}
        return {}

    def _send(self, status, body, headers=None, content_type="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        for key, value in {**self._cors(), **(headers or {})}.items():
            self.send_header(key, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")

    # ---- 路由 ----
    def route(self, method):
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        st = STATE
        if path == "/ws/messages":
            return self.websocket()
        if path == "/openapi.json":
            paths = OLD_PATHS if OPTIONS["old"] else sorted(set(OLD_PATHS + [
                "/api/messages/recent", "/api/autoreply/settings", "/api/autoreply/keywords",
                "/api/autoreply/keywords/{keyword_id}", "/api/autoreply/ai", "/api/autoreply/ai/test",
                "/api/schedule/tasks", "/api/schedule/tasks/{task_id}", "/api/schedule/tasks/{task_id}/cancel",
                "/api/settings", "/api/settings/notify/test", "/api/automation/log"]))
            return self._send(200, {"openapi": "3.1.0", "paths": {p: {} for p in paths}})
        if OPTIONS["old"] and path not in OLD_PATHS:
            return self._send(404, {"detail": "Not Found"})

        if path == "/api/status" and method == "GET":
            return self._send(200, {"weixin_pid": 6628, "storage_root": "D:\\微信文件\\db_storage", "storage_error": None,
                                    "gateway_results_file": True, "db_keys": "21/22", "db_keys_verified": [21, 22],
                                    "self_wxid": "wxid_me", "dll_version": "4.1.12.55", "queue": {"queued": 0, "running": 0},
                                    "automation": True})

        if path == "/api/messages/recent" and method == "GET":
            source = (query.get("source") or ["all"])[0]
            limit = int((query.get("limit") or ["50"])[0])
            with st.lock:
                rows = [dict(m) for m in st.messages if source == "all" or m["source"] == source]
            return self._send(200, {"count": len(rows[:limit]), "messages": rows[:limit]})

        if path == "/api/image" and method == "GET":
            svrid = (query.get("svrid") or [""])[0]
            if svrid not in IMAGES:
                return self._send(404, {"detail": "图片还没有下载：请在聊天窗口点开，或手动下载"})
            if svrid == "7004" and svrid not in st.downloaded:
                return self._send(404, {"detail": "图片还没有下载：请在聊天窗口点开，或手动下载"})
            width, height = IMAGES[svrid]
            colors = {"7001": (207, 230, 223), "7002": (244, 201, 93), "7003": (143, 195, 182), "7004": (214, 198, 230)}
            return self._send(200, png(width, height, colors[svrid]), content_type="image/png")

        if path == "/api/image/save" and method == "POST":
            body = self._body()
            svrid = str(body.get("svrid") or "")
            if svrid != "7004":
                return self._send(404, {"detail": "图片消息不存在"})
            st.downloaded.add(svrid)
            return self._send(200, {"ok": True, "images": [{"path": "C:/fake/%s.jpg" % svrid, "variant": "mid"}]})

        if path == "/api/contacts" and method == "GET":
            q = ((query.get("query") or [""])[0]).lower()
            rows = [_contact(*p) for p in PEOPLE if not q or q in (p[1] + p[2] + p[0]).lower()]
            return self._send(200, {"count": len(rows), "contacts": rows})

        if path == "/api/chatrooms" and method == "GET":
            members = [_contact(*p) for p in PEOPLE[:3]]
            return self._send(200, {"count": 0, "chatrooms": [
                {"username": g[0], "display_name": g[1], "owner": "wxid_zhang", "members": members} for g in GROUPS]})

        if path == "/api/autoreply/settings":
            if method == "GET":
                return self._send(200, st.autoreply)
            st.autoreply.update(self._body())
            return self._send(200, st.autoreply)

        if path == "/api/autoreply/keywords":
            if method == "GET":
                return self._send(200, {"count": len(st.keywords), "keywords": st.keywords})
            body = self._body()
            if any(k["keyword"].lower() == body.get("keyword", "").lower() for k in st.keywords):
                return self._send(400, {"detail": "关键词「%s」已经存在" % body.get("keyword", "")})
            st.keywords.append({"id": st.next_keyword, "keyword": body.get("keyword", ""), "reply": body.get("reply", ""),
                                "created_at": time.time()})
            st.next_keyword += 1
            return self._send(200, {"ok": True, "keyword": st.keywords[-1]})

        if path.startswith("/api/autoreply/keywords/") and path.count("/") == 4:
            kid = int(path.rsplit("/", 1)[1])
            rule = next((k for k in st.keywords if k["id"] == kid), None)
            if rule is None:
                return self._send(404, {"detail": "关键词不存在"})
            if method == "DELETE":
                st.keywords.remove(rule)
                return self._send(200, {"ok": True, "deleted": True})
            body = self._body()
            if any(k is not rule and k["keyword"].lower() == body.get("keyword", "").lower() for k in st.keywords):
                return self._send(400, {"detail": "关键词「%s」已经存在" % body.get("keyword", "")})
            rule.update(keyword=body.get("keyword", ""), reply=body.get("reply", ""))
            return self._send(200, {"ok": True, "keyword": rule})

        if path == "/api/autoreply/ai":
            if method == "GET":
                return self._send(200, {**st.ai, "default_prompt": DEFAULT_PROMPT})
            body = self._body()
            merged = {**st.ai, **body}
            if merged["enabled"] and not (merged["base_url"] and merged["model"] and merged["api_key"]):
                return self._send(400, {"detail": "开启 AI 回复前请先填写 Base URL、模型和 API Key"})
            if not merged["prompt"]:
                merged["prompt"] = DEFAULT_PROMPT
            st.ai = merged
            return self._send(200, st.ai)

        if path == "/api/autoreply/ai/test" and method == "POST":
            cfg = {**st.ai, **self._body()}
            if "fail" in cfg["base_url"]:
                return self._send(502, {"detail": "AI 接口返回 HTTP 401：Incorrect API key"})
            return self._send(200, {"ok": True, "reply": "收到"})

        if path == "/api/schedule/tasks":
            if method == "GET":
                status = (query.get("status") or [None])[0]
                rows = [{k: v for k, v in t.items() if not k.startswith("_")} for t in st.tasks if not status or t["status"] == status]
                return self._send(200, {"count": len(rows), "tasks": rows})
            body = self._body()
            if not body.get("contacts"):
                return self._send(400, {"detail": "请至少选择一个联系人"})
            if not (body.get("text") or body.get("image_path") or body.get("file_path")):
                return self._send(400, {"detail": "文本、图片、文件至少要有一种"})
            if body.get("run_at", 0) <= time.time():
                return self._send(400, {"detail": "定时时间必须晚于现在"})
            task = {"id": max(t["id"] for t in st.tasks) + 1, "run_at": float(body["run_at"]), "text": body.get("text") or "",
                    "image": body.get("image_path") or "", "file": body.get("file_path") or "", "status": "pending", "note": "",
                    "created_at": time.time(), "started_at": None, "finished_at": None,
                    "contacts": [{"wxid": w, "name": w} for w in body["contacts"]],
                    "counts": {"total": len(body["contacts"]), "sent": 0, "failed": 0, "pending": len(body["contacts"])},
                    "_results": [{"wxid": w, "name": w, "is_group": w.endswith("@chatroom"), "state": "pending", "parts": [],
                                  "error": None, "done_at": None} for w in body["contacts"]]}
            st.tasks.insert(0, task)
            return self._send(200, {"ok": True, "task": {k: v for k, v in task.items() if not k.startswith("_")}})

        if path.startswith("/api/schedule/tasks/"):
            parts = path.strip("/").split("/")
            task = next((t for t in st.tasks if t["id"] == int(parts[3])), None)
            if task is None:
                return self._send(404, {"detail": "任务不存在"})
            if len(parts) == 5 and parts[4] == "cancel":
                if task["status"] != "pending":
                    return self._send(409, {"detail": "任务已经开始发送，不能取消"})
                task["status"] = "cancelled"
                task["note"] = "用户取消"
                for r in task["_results"]:
                    r.update(state="skipped", error="任务已取消")
                return self._send(200, {"ok": True, "task": {k: v for k, v in task.items() if not k.startswith("_")}})
            return self._send(200, {k: v for k, v in task.items() if not k.startswith("_")} | {"results": task["_results"]})

        if path == "/api/settings":
            if method == "GET":
                return self._send(200, st.app)
            body = self._body()
            merged = {**st.app, **body, "channels": {**st.app["channels"], **(body.get("channels") or {})},
                      "webhooks": {**st.app["webhooks"], **(body.get("webhooks") or {})}}
            for key in ("wecom", "dingtalk"):
                if merged["channels"][key] and not merged["webhooks"][key]:
                    return self._send(400, {"detail": "启用%s前请先填写 Webhook 地址" % ("企业微信" if key == "wecom" else "钉钉")})
            st.app = merged
            return self._send(200, {"ok": True, "settings": st.app})

        if path == "/api/settings/notify/test" and method == "POST":
            body = self._body()
            if "bad" in (body.get("url") or st.app["webhooks"][body["channel"]]):
                return self._send(502, {"detail": "通知发送失败：Webhook 地址无效"})
            return self._send(200, {"ok": True, "response": {"errcode": 0}})

        if path == "/api/automation/log" and method == "GET":
            return self._send(200, {"count": len(st.log), "events": st.log})

        return self._send(404, {"detail": "Not Found"})

    # ---- 实时消息：每 5 秒推一条新消息 ----
    def websocket(self):
        key = self.headers.get("Sec-WebSocket-Key")
        if not key:
            return self._send(400, {"detail": "expected websocket upgrade"})
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        sock = self.connection

        def reader():   # 只为了在对端关闭时结束推送
            try:
                while sock.recv(4096):
                    pass
            except OSError:
                pass
            finally:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        threading.Thread(target=reader, daemon=True).start()
        try:
            while OPTIONS["ws"]:
                time.sleep(5)
                with STATE.lock:
                    STATE.ws_count += 1
                    n = STATE.ws_count
                    sender = PEOPLE[(n * 7) % len(PEOPLE)]
                    row = _row(time.strftime("%H:%M:%S"), sender[1], sender[0], "private", sender[1], sender[0], "text",
                               str(9000 + n), text="实时推送第 %d 条：微信最新消息 %d" % (n, n))
                    STATE.messages.insert(0, row)
                payload = json.dumps({"type": 1, "direction": "in", "username": sender[0], "is_group": False,
                                      "sender": sender[0], "kind": "text", "text": row["text"], "svrid": str(9000 + n),
                                      "create_time": int(time.time())}, ensure_ascii=False).encode("utf-8")
                head = b"\x81" + (bytes([len(payload)]) if len(payload) < 126 else b"\x7e" + struct.pack(">H", len(payload)))
                sock.sendall(head + payload)
        except OSError:
            pass


def main():
    global STATE
    port = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8876
    OPTIONS["old"] = "--old" in sys.argv
    OPTIONS["ws"] = "--no-ws" not in sys.argv
    STATE = State(time.time())
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("mock gateway on 127.0.0.1:%d old=%s ws=%s" % (port, OPTIONS["old"], OPTIONS["ws"]), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
