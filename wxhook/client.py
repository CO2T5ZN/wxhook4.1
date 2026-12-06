# -*- coding: utf-8 -*-
"""wxhook.client — 与常驻网关（research/gateway.py）通信的客户端，以及联系人存储的组合。

网关通过两个 JSON Lines 文件交换命令/结果：logs/gateway_cmd.jsonl（写）与 logs/gateway_result.jsonl（读），
事件流写入 logs/gateway_trace.jsonl。本模块封装这些细节。
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict
from typing import Iterator

from . import db as dbmod
from .contacts import ContactStore
from .parser import CHATROOM_SUFFIX, TYPE_APP, TYPE_IMAGE, FileInfo, parse_message


class GatewayError(RuntimeError):
    pass


class GatewayClient:
    def __init__(self, root: str, storage_root: str, self_wxid: str = "", persist_queue: bool = False):
        self.root = root
        self.logs = os.path.join(root, "logs")
        self.cmd_path = os.path.join(self.logs, "gateway_cmd.jsonl")
        self.result_path = os.path.join(self.logs, "gateway_result.jsonl")
        self.trace_path = os.path.join(self.logs, "gateway_trace.jsonl")
        self.events_path = os.path.join(self.logs, "gateway_events.jsonl")
        self.storage_root = storage_root
        # 数据目录名是 <wxid>_<数字>（如 wxid_xxx_5969），真正的 wxid 不带后缀
        self.self_wxid = self_wxid or re.sub(r"_\d+$", "", os.path.basename(os.path.dirname(storage_root)))
        self.keys = dbmod.load_wxid_keys(root, self.self_wxid)
        self.contacts = ContactStore(storage_root, self.keys)
        self._messages = None
        self._images = None
        self._files = None
        self._persist_queue = persist_queue
        self._send_queue = None

    # ---- 底层：命令/结果 ----
    def _result_pos(self) -> int:
        return os.path.getsize(self.result_path) if os.path.exists(self.result_path) else 0

    def call(self, fn: str, args: dict | None = None, timeout: float = 15.0) -> dict:
        pos = self._result_pos()
        line = json.dumps({"cmd": "rpc", "fn": fn, "args": args or {}}, ensure_ascii=False) + "\n"
        with open(self.cmd_path, "a", encoding="utf-8") as f:
            f.write(line)
        t0 = time.time()
        while time.time() - t0 < timeout:
            if os.path.exists(self.result_path) and os.path.getsize(self.result_path) > pos:
                with open(self.result_path, encoding="utf-8") as f:
                    f.seek(pos)
                    chunk = f.read()
                # 只处理完整的行（网关可能正在写最后一行）
                if chunk.endswith("\n"):
                    lines = chunk.splitlines(keepends=True)
                else:
                    lines = chunk[:chunk.rfind("\n") + 1].splitlines(keepends=True)
                for ln in lines:
                    pos += len(ln.encode("utf-8"))
                    if not ln.strip():
                        continue
                    r = json.loads(ln)
                    if not r.get("ok"):
                        raise GatewayError(r.get("error", "unknown error"))
                    return r.get("result") or {}
            time.sleep(0.05)
        raise GatewayError("gateway timeout: is the gateway process running and attached?")

    def raw(self, cmd: dict, timeout: float = 15.0) -> dict:
        """发任意控制命令（如调试探针的 {"cmd": "eval", "code": ...}），结果读法同 call。"""
        pos = self._result_pos()
        with open(self.cmd_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(cmd, ensure_ascii=False) + "\n")
        t0 = time.time()
        while time.time() - t0 < timeout:
            if os.path.exists(self.result_path) and os.path.getsize(self.result_path) > pos:
                with open(self.result_path, encoding="utf-8") as f:
                    f.seek(pos)
                    chunk = f.read()
                cut = chunk.rfind("\n") + 1
                if cut <= 0:
                    time.sleep(0.05)
                    continue
                for ln in chunk[:cut].splitlines():
                    if not ln.strip():
                        continue
                    r = json.loads(ln)
                    if not r.get("ok"):
                        raise GatewayError(r.get("error", "unknown error"))
                    return r.get("result")
            time.sleep(0.05)
        raise GatewayError("gateway timeout: is the gateway process running and attached?")

    # ---- 发送 ----
    def queue(self):
        """全局发送队列（单例，见 wxhook.sendqueue）：get(id) 查单条状态，snapshot() 看全部。

        persist_queue=True（server 用）时条目实时落盘到 logs/send_queue.db（SQLite）：服务重启后没发完的条目
        由 restore() 载回队列继续发送，重启前发过的条目也能按 id 查到状态。创建失败（比如库被别的进程占着）
        会抛异常且不缓存，下次调用重试。
        """
        if self._send_queue is None:
            from .sendqueue import SendQueue
            q = SendQueue(self._send_direct,
                          store_path=os.path.join(self.root, "logs", "send_queue.db") if self._persist_queue else None)
            q.restore()
            q.start()
            self._send_queue = q
        return self._send_queue

    def _send_direct(self, kind: str, args: dict) -> dict:
        """发送队列的派发回调：执行真实发送。"""
        m = {"text": self._send_text_direct, "file": self._send_file_direct,
             "image": self._send_image_direct, "quote": self._send_quote_direct}
        fn = m.get(kind)
        if fn is None:
            raise GatewayError("unknown send kind: %s" % kind)
        return fn(**args)

    def send_text(self, to: str, text: str, at: list | str | None = None, allow_group: bool = True) -> dict:
        """发送文本（进入全局发送队列，入队即返回 {"id", "position"}）。

        at 为 wxid 列表（或逗号分隔字符串），仅在群里有意义。结果（含失败原因）用
        send_queue().get(id) 或 HTTP GET /api/queue?id= 查询。
        """
        return self.queue().enqueue("text", {"to": to, "text": text, "at": at, "allow_group": allow_group})

    def _send_text_direct(self, to: str, text: str, at: list | str | None = None, allow_group: bool = True) -> dict:
        """队列派发线程调用的真实发送。"""
        if to.endswith("@chatroom") and not allow_group:
            raise GatewayError("group send disabled by caller (pass allow_group=True)")
        atlist = ""
        if at:
            atlist = ",".join(at) if isinstance(at, (list, tuple)) else str(at)
        return self.call("sendtext2", {"to": to, "text": text, "at": atlist})

    def _check_target(self, to: str, allow_group: bool) -> None:
        if to.endswith("@chatroom") and not allow_group:
            raise GatewayError("group send disabled by caller (pass allow_group=True)")

    @property
    def messages(self):
        """消息库读取器（按需创建）。"""
        if self._messages is None:
            from .messages import MessageStore
            self._messages = MessageStore(self.storage_root, self.keys)
        return self._messages

    @property
    def images(self):
        """图片缓存解密/保存器（按需创建）。"""
        if self._images is None:
            from .images import ImageStore
            self._images = ImageStore(self.root, client=self, storage_root=self.storage_root)
        return self._images

    def save_image(self, to: str, svrid, variant: str = "best", wait: float = 0.0, out_dir: str | None = None) -> list:
        """把某个会话里的一条图片消息（按 svrid）解密保存成普通图片文件，返回 [{"path": 本地路径, ...}]。

        微信把图片缓存在 msg\\attach\\<md5(会话)>\\<yyyy-mm>\\Img\\<name>.dat（V2 加密），<name> 记在消息库的
        packed_info_data 里；密钥由网关从账号对象读出。variant: best | hd | mid | thumb | all；
        wait：消息还没写进解密副本 / 图片还没下载时最多等多少秒。
        out_dir：保存目录；给定时存到自己指定的目录（文件名仍为 <svrid>_<变体>.<扩展名>），不给存 images/<会话>/。
        """
        return self.images.save(to, str(svrid), variant=variant, wait=wait, out_dir=out_dir)

    def fetch_file(self, to: str, svrid, out_dir: str | None = None, wait: float = 0.0) -> dict:
        r"""按需保存文件消息：把某条文件消息已下载的缓存文件（msg\file\<年-月>\<文件名>，明文）
        拷贝到 out_dir（不给则存 files/<会话>/），返回 {"path", "name", "size", ...}。

        文件只有在界面点过下载（或命中微信的自动下载设置）后才在缓存里；未下载会抛 FileError。
        """
        if self._files is None:
            from .files import FileStore
            self._files = FileStore(self.root, client=self, storage_root=self.storage_root)
        return self._files.save(to, str(svrid), out_dir=out_dir, wait=wait)

    def image_config(self, auto: int | None = None) -> dict:
        """收到图片后自动补发哪种下载：auto=None 只查询；0 只留缩略图 / 1 中图 / 2 高清。"""
        return self.call("imgcfg", {"auto": auto} if auto is not None else {})

    def _refer_from_db(self, chat: str, svrid: str) -> dict | None:
        """按 svrid 在会话的消息表里找到那条消息，整理成引用所需的字段；找不到返回 None。"""
        try:
            ms = self.messages
            with ms.lock:
                ms.refresh()
                loc = ms.find_table(chat)
                if loc is None:
                    return None
                c, t = loc
                cols = [d[0] for d in c.execute('select * from "%s" limit 1' % t).description]
                row = c.execute('select * from "%s" where server_id = ? limit 1' % t, (int(svrid),)).fetchone()
                if row is None:
                    return None
                d = dict(zip(cols, row))
                pm = ms.parse(chat, row, self.self_wxid)
        except Exception:  # noqa: BLE001 - 库不可用时不影响显式传入 refer 字段的调用
            return None
        content = pm.text or ""
        title = ""
        if pm.type != 1:
            content = pm.raw_content or pm.text or ""   # 非文本：引用里放该消息的原始 XML（图片 <msg><img>、文件 <msg><appmsg>，2026-12-02 23:45 验证）
            if getattr(pm, "file", None) and pm.file.name:
                title = pm.file.name
        return {"sender": pm.sender, "chat": chat, "type": int(pm.type), "subtype": int(pm.subtype), "svrid": str(d["server_id"]),
                "create_s": int(d.get("create_time") or 0), "create_ms": int(d.get("sort_seq") or 0), "local_id": int(d.get("local_id") or 0),
                "content": content, "source": pm.msg_source or "", "title": title}

    def _resolve_refer(self, to: str, refer) -> dict | None:
        """refer 可以是：svrid（字符串/数字，自动从本地库查）、事件字典（WS 推送的那种）、或含所需字段的字典。"""
        r: dict = {}
        if isinstance(refer, (str, int)):
            r = self._refer_from_db(to, str(refer)) or {}
            if not r:
                return None
        elif isinstance(refer, dict):
            r = dict(refer)
            if r.get("svrid") and not r.get("content"):
                r = {**(self._refer_from_db(to, str(r["svrid"])) or {}), **{k: v for k, v in r.items() if v not in (None, "")}}
        else:
            raise GatewayError("refer must be a dict, an svrid string or an int")
        # 事件字典的字段名 → 引用字段
        if not r.get("sender"):
            r["sender"] = refer.get("sender") or refer.get("from") if isinstance(refer, dict) else ""
        if not r.get("chat"):
            r["chat"] = (refer.get("username") or refer.get("to") if isinstance(refer, dict) else "") or to
        if not r.get("content") and isinstance(refer, dict):
            r["content"] = refer.get("raw_content") or refer.get("text") or ""
        if not r.get("source") and isinstance(refer, dict):
            r["source"] = refer.get("msg_source") or ""
        if not r.get("create_s") and isinstance(refer, dict) and refer.get("create_time"):
            r["create_s"] = int(refer["create_time"])
        if not r.get("create_ms"):
            r["create_ms"] = int(r.get("create_s") or 0) * 1000
        r.setdefault("type", 1)
        r.setdefault("subtype", 0)
        r.setdefault("local_id", 0)
        r["svrid"] = str(r.get("svrid") or "")
        if not r["svrid"] or not r["sender"]:
            return None
        # 发言人显示名 / 微信号别名
        if not r.get("name") or not r.get("alias"):
            try:
                for ct in self.contacts.find(r["sender"]):
                    r.setdefault("name", ct.display_name or ct.nickname or "")
                    r.setdefault("alias", ct.alias or "")
                    break
            except Exception:  # noqa: BLE001
                pass
        return r

    def send_quote(self, to: str, text: str, refer, allow_group: bool = True) -> dict:
        """引用回复（进入全局发送队列，入队即返回 {"id", "position"}）。"""
        return self.queue().enqueue("quote", {"to": to, "text": text, "refer": refer, "allow_group": allow_group})

    def _send_quote_direct(self, to: str, text: str, refer, allow_group: bool = True) -> dict:
        """队列派发线程调用的真实发送（2026-12-02 22:45 验证通过：库内 status=2、服务器 ID，<refermsg> 内容正确）。

        refer 三种写法：
          · svrid（字符串/数字）：从本地消息库里查出被引用消息的发言人、正文、时间、msgsource；
          · WS 推送的事件字典（含 svrid / sender / content 等）；
          · 自己拼的字典：sender, chat, type, subtype, svrid, create_s(秒), create_ms, local_id, content, source(msgsource), name, alias。
        引用图片 / 文件时 content 放该消息的原始 XML（库里的 message_content），已验证与界面发的 <refermsg> 逐字段一致。
        传 svrid 时会重新解密消息库（约 10 秒）。
        """
        self._check_target(to, allow_group)
        r = self._resolve_refer(to, refer)
        if r is None:
            raise GatewayError("cannot resolve the quoted message: pass an svrid that exists in the local database for this chat, "
                               "or a refer dict with at least svrid, sender, content, create_s, source")
        return self.call("sendobj", {"kind": "quote", "to": to, "text": text, "refer": r})

    def send_file(self, to: str, path: str, name: str | None = None, allow_group: bool = True) -> dict:
        """发送本地文件（进入全局发送队列，入队即返回 {"id", "position"}）。"""
        return self.queue().enqueue("file", {"to": to, "path": path, "name": name, "allow_group": allow_group})

    def _send_file_direct(self, to: str, path: str, name: str | None = None, allow_group: bool = True) -> dict:
        """队列派发线程调用的真实发送（2026-12-02 验证通过）：按界面布局构造基类消息对象（类型 49/6 + 路径 + 文件名 + 大小），上传由微信自己的流水线完成。"""
        self._check_target(to, allow_group)
        if not os.path.isfile(path):
            raise GatewayError(f"file not found: {path}")
        return self.call("sendobj", {"kind": "file", "to": to, "path": os.path.abspath(path), "name": name or "",
                                     "size": os.path.getsize(path)})

    def send_image(self, to: str, path: str, name: str | None = None, allow_group: bool = True) -> dict:
        """发送本地图片（进入全局发送队列，入队即返回 {"id", "position"}）。"""
        return self.queue().enqueue("image", {"to": to, "path": path, "name": name, "allow_group": allow_group})

    def _send_image_direct(self, to: str, path: str, name: str | None = None, allow_group: bool = True) -> dict:
        """队列派发线程调用的真实发送（2026-12-02 验证通过）：按界面布局构造图片消息对象（类型 3 + 路径 + 文件名 + 大小）。"""
        self._check_target(to, allow_group)
        if not os.path.isfile(path):
            raise GatewayError(f"file not found: {path}")
        return self.call("sendobj", {"kind": "image", "to": to, "path": os.path.abspath(path), "name": name or "",
                                     "size": os.path.getsize(path)})

    # ---- 事件流（网关 hook 捕获的消息） ----
    def iter_lines(self, path: str, follow: bool = True, poll: float = 0.2, from_end: bool = False, should_stop=None):
        """按行读取一个 JSON Lines 文件（跟随模式会一直等待新行）。按字节定位，只处理完整的行。

        should_stop：可选的回调，返回 True 时结束跟随（给需要及时停下的常驻线程用）。
        """
        pos = os.path.getsize(path) if (from_end and os.path.exists(path)) else 0
        if not from_end and os.path.exists(path):
            with open(path, "rb") as f:
                for raw in f.read().split(b"\n"):
                    if raw.strip():
                        pos += len(raw) + 1
                        yield raw.decode("utf-8", "replace").strip()
        while follow and not (should_stop and should_stop()):
            if os.path.exists(path):
                size = os.path.getsize(path)
                if size < pos:
                    pos = 0
                if size > pos:
                    with open(path, "rb") as f:
                        f.seek(pos)
                        chunk = f.read()
                    cut = chunk.rfind(b"\n") + 1
                    if cut > 0:
                        pos += cut
                        for raw in chunk[:cut].split(b"\n"):
                            if raw.strip():
                                yield raw.decode("utf-8", "replace").strip()
            time.sleep(poll)

    def iter_trace(self, follow: bool = True, poll: float = 0.3) -> Iterator[dict]:
        """按行读取网关 trace（跟随模式会一直等待新行）。"""
        for ln in self.iter_lines(self.trace_path, follow=follow, poll=poll):
            yield json.loads(ln)

    def parse_hook_message(self, m: dict) -> dict:
        """把网关上报的消息字段（research/gateway.js 的 readOutgoing / readIncoming）解析成 ParsedMessage 字典。"""
        raw_from, raw_to, raw_sender = m.get("from") or "", m.get("to") or "", m.get("sender") or ""
        direction = m.get("dir") or "in"
        if direction == "out":
            username = m.get("talker") or raw_to or ""      # 本机发出的：wrapper+0x38 是会话
        else:
            # 同步到的消息（RecvForSync）里 MessageInfo +0x18(from) 是发消息的一方、+0x38(to) 是收消息的一方（2026-12-05 实测 107 条）：
            # 别人发来的 from 就是会话（群 ID 或对方 wxid），to 是自己；自己在别的设备上发出、同步过来的正相反。
            mine = bool(self.self_wxid) and self.self_wxid in (raw_from, raw_sender)
            username = raw_from if raw_from.endswith(CHATROOM_SUFFIX) else (raw_to if mine else (raw_from or raw_to))
            if mine:
                direction = "out"                            # 自己发的：按发出方向处理，自动回复不响应
        base_type = int(m.get("type") or 0)
        subtype = int(m.get("subtype") or 0)
        content = m.get("content") or ""
        source = m.get("source") or ""
        real_sender = raw_sender or raw_from or ""
        pm = parse_message(username, content, source, (subtype << 32) | base_type, self_wxid=self.self_wxid,
                           real_sender=real_sender, at_list=m.get("atlist") or None, refer=m.get("refer"))
        if base_type == TYPE_IMAGE and pm.image is not None and not pm.image.md5 and m.get("md5"):
            # 发送路径上的图片：此时还没生成 <img> XML，只有 md5
            pm.image.md5 = m["md5"]
        d = pm.to_dict()
        d["direction"] = direction
        d["cls"] = m.get("cls") or ""
        d["svrid"] = m.get("svrid") or ""
        # 创建时间：优先用毫秒值换算（hook 里 +0x160/+0x164 两个位置随消息类型而异）
        try:
            ms = int(m.get("create_ms") or 0)
        except (TypeError, ValueError):
            ms = 0
        d["create_time"] = (ms // 1000) if ms > 10**11 else (m.get("create") or 0)
        d["status"] = m.get("status") or 0
        # 本机发出的图片/文件：微信流水线处理前的本地文件信息（此时还没有 XML，所以文件类按类型补出 kind）
        if m.get("path"):
            name = m.get("title") or ""
            d["local_path"] = m["path"]
            d["file_name"] = name
            d["file_size"] = int(m.get("size") or 0)
            local = {"local_path": m["path"], "file_name": name, "size": d["file_size"]}
            if base_type == TYPE_APP and subtype == 6 and d.get("kind") != "file":
                d["kind"] = "file"
                d["text"] = d.get("text") or name
                d["file"] = asdict(FileInfo(name=name, size=d["file_size"]))
            elif base_type == TYPE_IMAGE and not (d.get("image") or {}).get("md5") and not (d.get("image") or {}).get("cdn_big_url"):
                d["image"] = local   # 发送路径上还没有 <img> XML / CDN 地址，先用本地文件信息
        return d

    def iter_events(self, follow: bool = True, from_end: bool = True, should_stop=None) -> Iterator[dict]:
        """读取解析后的消息事件（来自 logs/gateway_events.jsonl）。from_end=True 时只推送之后到达的新消息；
        should_stop 返回 True 时结束跟随。
        """
        for ln in self.iter_lines(self.events_path, follow=follow, from_end=from_end, should_stop=should_stop):
            try:
                ev = json.loads(ln)
            except ValueError:
                continue
            if ev.get("t") != "msg":
                continue
            try:
                d = self.parse_hook_message(ev.get("msg") or {})
            except Exception:  # noqa: BLE001
                continue
            d["wall"] = time.strftime("%H:%M:%S", time.localtime((ev.get("wall") or 0) / 1000))
            yield d


__all__ = ["GatewayClient", "GatewayError"]
