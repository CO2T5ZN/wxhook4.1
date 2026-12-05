# -*- coding: utf-8 -*-
"""wxhook.server — HTTP + WebSocket 服务（FastAPI）。

运行：python -m wxhook.server  （默认 127.0.0.1:8765；可用环境变量 WXHOOK_HOST/WXHOOK_PORT 修改）
前提：微信已登录且网关已 attach（scripts/recover.ps1 或 research/gateway.py attach:<pid>）。

接口：
  GET  /api/status                 微信进程 / 网关 / 密钥状态
  GET  /api/contacts?query=        联系人（可按 wxid/昵称/备注模糊过滤）
  GET  /api/chatrooms              群及成员
  POST /api/send/text              {to, text, at?: [wxid], allow_group?: true}  —— 发送全部进入全局队列（限速：同会话 1~2s、跨会话 3~4s），
                                   入队即返回 {"id", "position"}；结果用 GET /api/queue?id= 查询
  POST /api/send/file              {to, path, name?, allow_group?: true}     本地文件
                                   （文件 / 图片 / 引用回复同上，均入队）
  POST /api/send/image             {to, path, name?, allow_group?: true}     本地图片
  POST /api/send/quote             {to, text, refer, allow_group?: true}
                                   refer = 被引用消息的 svrid（自动查本地库）或事件字典 / {svrid, sender, content, ...}
  POST /api/file/save              {to, svrid, out_dir?, wait?}  按需保存文件消息（先在界面下载过才有缓存）：
                                   定位 msgile\ 缓存里的文件，拷贝到 out_dir（默认 files/<会话>/）并返回本地路径
  POST /api/image/save             {to, svrid, variant?, wait?, out_dir?}  按需保存：把一条图片消息解密保存成普通图片，
                                   返回本地路径（默认 images/<会话>/…；给 out_dir 就直接存那个目录，不再套会话子目录）
  GET  /api/image?to=&svrid=       同上，直接返回图片文件
  GET / POST /api/image/config     {auto: 0|1}  收到图片后是否自动补发中图下载（默认开；走完整 wrapper 链构建对象后发 level 2 请求）
  WS   /ws/messages                推送解析后的实时消息（网关 hook 捕获的收发消息）；
                                   图片消息本身就是一条普通消息事件（含 CDN 信息），默认不再自动落盘；
                                   要不要在收到时就保存成文件由 /api/image/config 的 autosave 控制（默认关）。
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import threading
import time
from typing import Optional, Union

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import db as dbmod
from . import wxenv
from .client import GatewayClient, GatewayError
from .files import FileError
from .images import ImageError, VARIANTS
from .parser import TYPE_IMAGE

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

app = FastAPI(title="wxhook", version="0.1.0")
_client: Optional[GatewayClient] = None
_storage: Optional[str] = None
_lock = threading.Lock()


@app.exception_handler(wxenv.StorageError)
def _storage_error_handler(request, exc: wxenv.StorageError):
    return JSONResponse(status_code=503, content={"ok": False, "error": str(exc)})


def _storage_root() -> str:
    global _storage
    if _storage is None:
        _storage = wxenv.storage_root()
    return _storage


def get_client() -> GatewayClient:
    global _client
    with _lock:
        if _client is None:
            _client = GatewayClient(ROOT, _storage_root())
        return _client


class SendTextRequest(BaseModel):
    to: str
    text: str
    at: Optional[list] = None
    allow_group: bool = True   # 群聊发送已于 2026-12-02 用极简 hook 配置验证通过


class SendMediaRequest(BaseModel):
    to: str
    path: str                   # 本地文件的完整路径
    name: Optional[str] = None  # 显示的文件名（默认取路径末段）
    allow_group: bool = True


class SendQuoteRequest(BaseModel):
    to: str
    text: str                   # 回复正文
    refer: Union[dict, str, int]   # 被引用消息：svrid（查本地库）/ WS 事件字典 / 自备字段字典
    allow_group: bool = True


class ImageSaveRequest(BaseModel):
    to: str
    svrid: Union[str, int]      # 图片消息的服务器 ID
    variant: str = "best"       # best | hd | mid | thumb | all
    wait: float = 0.0           # 消息还没写进解密副本 / 图片还没下载时最多等多少秒
    out_dir: Optional[str] = None   # 保存目录；不给存 images/<会话>/，给了存自己指定的目录


class FileSaveRequest(BaseModel):
    to: str
    svrid: Union[str, int]      # 文件消息的服务器 ID
    out_dir: Optional[str] = None   # 保存目录；不给存 files/<会话>/，给了存自己指定的目录
    wait: float = 0.0           # 消息还没写进解密副本时最多等多少秒


class ImageConfigRequest(BaseModel):
    auto: int = 1               # 0 只留微信自下的缩略图；1 收到图片就自动补发中图下载（默认开）。
                                # 实现走完整 wrapper 链（0x17BAD10 → 0xA66580 构建完整 MessageInfo 后发 level 2 请求），见 STATUS.md 3.6。
    autosave: Optional[bool] = None   # 收到图片是否自动保存到 images/<会话>/（默认关，按需用 /api/image/save）


IMAGE_WAIT = 45.0       # WS 推送后为收到图片等待的上限（秒）
IMAGE_UPGRADE = 10.0    # 先推到手的缩略图；中图 / 高清在这段时间内落地就再推一条升级事件
IMAGE_AUTOSAVE = False  # 收到图片是否自动保存（默认关：只推消息事件，图片按需用 /api/image/save 存指定目录）
_img_q: "queue.Queue[tuple]" = queue.Queue()
_img_thread: Optional[threading.Thread] = None
_ws_queues: set = set()
_ws_lock = threading.Lock()

_MEDIA = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp",
          "wxgf": "application/octet-stream"}


def _push_image_event(chat, svrid, imgs):
    best = imgs[0]
    ev = {"type": "image", "username": chat, "svrid": svrid}
    ev.update({k: best[k] for k in ("path", "variant", "format", "size", "md5")})
    if len(imgs) > 1:
        ev["images"] = imgs
    with _ws_lock:
        targets = list(_ws_queues)
    for q in targets:
        q.put(ev)


def _image_worker():
    """把收到的图片逐条解密保存，结果推给所有 WebSocket 客户端。

    微信收到图片先只下缩略图（中图 / 高清由网关在同一时刻补发下载，见 gateway.js 的 ImgTask），
    所以先把到手的版本推出去；如果只是缩略图，再等一会儿看中图 / 高清落地没有，落地了就再推一条。
    """
    while True:
        chat, svrid = _img_q.get()
        try:
            imgs = get_client().save_image(chat, svrid, "best", IMAGE_WAIT)
        except Exception as e:  # noqa: BLE001 - 任何异常都不能让这个常驻线程退出
            with _ws_lock:
                targets = list(_ws_queues)
            for q in targets:
                q.put({"type": "image", "username": chat, "svrid": svrid, "error": "%s: %s" % (type(e).__name__, e)})
            continue
        _push_image_event(chat, svrid, imgs)
        if imgs[0]["variant"] != "thumb":
            continue
        deadline = time.time() + IMAGE_UPGRADE
        while time.time() < deadline:
            time.sleep(1.5)
            try:
                better = get_client().save_image(chat, svrid, "best", 0)
            except Exception:  # noqa: BLE001
                break
            if better[0]["variant"] != "thumb":
                _push_image_event(chat, svrid, better)
                break


def _start_image_worker():
    global _img_thread
    if _img_thread is None:
        _img_thread = threading.Thread(target=_image_worker, daemon=True)
        _img_thread.start()


@app.get("/api/status")
def status():
    logs = os.path.join(ROOT, "logs")
    storage = storage_err = None
    try:
        storage = _storage_root()
    except wxenv.StorageError as e:
        storage_err = str(e)
    self_wxid = wxenv.wxid_of(storage) if storage else ""
    solved = total = 0
    if self_wxid:
        keymap_path = os.path.join(dbmod.keys_dir(ROOT, self_wxid), "dbkeys_map.json")
        if os.path.exists(keymap_path):
            with open(keymap_path, encoding="utf-8") as f:
                m = json.load(f)
            total = len(m)
            solved = sum(1 for v in m.values() if v.get("key"))
    return {"weixin_pid": wxenv.main_pid(), "storage_root": storage, "storage_error": storage_err,
            "gateway_results_file": os.path.exists(os.path.join(logs, "gateway_result.jsonl")),
            "db_keys": f"{solved}/{total}", "self_wxid": self_wxid, "dll_version": "4.1.12.55"}


@app.get("/api/contacts")
def contacts(query: str = Query("")):
    c = get_client()
    lst = c.contacts.find(query) if query else c.contacts.contacts()
    return {"count": len(lst), "contacts": [ct.to_dict() for ct in lst]}


@app.get("/api/chatrooms")
def chatrooms():
    return {"count": 0, "chatrooms": [r.to_dict() for r in get_client().contacts.chatrooms(with_members=True)]}


@app.post("/api/send/text")
def send_text(req: SendTextRequest):
    """发送文本（进入全局发送队列）：入队即返回 {"id", "position"}，发送结果用 GET /api/queue?id= 查询。"""
    return {"ok": True, "queued": True, **get_client().send_text(req.to, req.text, req.at, allow_group=req.allow_group)}


@app.post("/api/send/file")
def send_file(req: SendMediaRequest):
    """发送文件（进入全局发送队列）：入队即返回 {"id", "position"}。"""
    return {"ok": True, "queued": True, **get_client().send_file(req.to, req.path, req.name, allow_group=req.allow_group)}


@app.post("/api/send/image")
def send_image(req: SendMediaRequest):
    """发送图片（进入全局发送队列）：入队即返回 {"id", "position"}。"""
    return {"ok": True, "queued": True, **get_client().send_image(req.to, req.path, req.name, allow_group=req.allow_group)}


@app.post("/api/send/quote")
def send_quote(req: SendQuoteRequest):
    """发引用回复（进入全局发送队列）：入队即返回 {"id", "position"}。"""
    return {"ok": True, "queued": True, **get_client().send_quote(req.to, req.text, req.refer, allow_group=req.allow_group)}


@app.get("/api/queue")
def queue_status(id: str = Query(None)):
    """查询发送队列：?id= 查单条（state: queued/running/sent/failed，失败带 error），不带 id 看全队列。"""
    c = get_client()
    if id:
        item = c.queue().get(id)
        if item is None:
            raise HTTPException(status_code=404, detail="queue item not found: %s" % id)
        return {"ok": True, "item": item}
    return {"ok": True, **c.queue().snapshot()}


def _save_image(to: str, svrid, variant: str, wait: float, out_dir: Optional[str] = None):
    if variant != "best" and variant != "all" and variant not in VARIANTS:
        raise HTTPException(status_code=400, detail="variant must be best, hd, mid, thumb or all")
    try:
        return get_client().save_image(to, svrid, variant, wait, out_dir)
    except ImageError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except GatewayError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@app.post("/api/file/save")
def save_file(req: FileSaveRequest):
    """按需保存文件消息：定位微信缓存里已下载的文件，拷贝到指定目录并返回路径。

    文件默认不落盘（只有事件推送）；缓存里没有时返回 404（提示先在界面上点一次下载）。
    """
    try:
        return {"ok": True, "file": get_client().fetch_file(req.to, req.svrid, req.out_dir, req.wait)}
    except FileError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except GatewayError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@app.post("/api/image/save")
def save_image(req: ImageSaveRequest):
    return {"ok": True, "images": _save_image(req.to, req.svrid, req.variant, req.wait, req.out_dir)}


def _image_config(auto: Optional[int]):
    try:
        return get_client().image_config(auto)
    except GatewayError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@app.get("/api/image/config")
def get_image_config():
    return {"auto": _image_config(None).get("auto"), "autosave": IMAGE_AUTOSAVE}


@app.post("/api/image/config")
def set_image_config(req: ImageConfigRequest):
    if req.auto not in (0, 1):
        raise HTTPException(status_code=400, detail="auto must be 0 (thumb only) or 1 (auto mid download)")
    global IMAGE_AUTOSAVE
    if req.autosave is not None:
        IMAGE_AUTOSAVE = bool(req.autosave)
    return {"ok": True, "config": {"auto": _image_config(req.auto).get("auto"), "autosave": IMAGE_AUTOSAVE}}


@app.get("/api/image")
def get_image(to: str = Query(...), svrid: str = Query(...), variant: str = "best", wait: float = 0.0):
    imgs = _save_image(to, svrid, variant, wait)
    return FileResponse(imgs[0]["path"], media_type=_MEDIA.get(imgs[0]["format"], "application/octet-stream"))


@app.websocket("/ws/messages")
async def ws_messages(ws: WebSocket):
    await ws.accept()
    loop = asyncio.get_event_loop()
    q: asyncio.Queue = asyncio.Queue()
    out_q: queue.Queue = queue.Queue()      # 图片保存线程 → 本连接

    def forward():
        # 工作线程里不能碰 asyncio 队列，先放进线程安全队列，再由下面的定时器搬到事件循环
        while True:
            item = out_q.get()
            asyncio.run_coroutine_threadsafe(q.put(item), loop)

    with _ws_lock:
        _ws_queues.add(out_q)
    _start_image_worker()
    threading.Thread(target=forward, daemon=True).start()

    def pump():
        try:
            for msg in get_client().iter_events(follow=True, from_end=True):
                asyncio.run_coroutine_threadsafe(q.put(msg), loop)
                svrid = str(msg.get("svrid") or "")
                if IMAGE_AUTOSAVE and msg.get("type") == TYPE_IMAGE and svrid not in ("", "0"):   # 本机发出的图片此时 svrid 还是 0
                    _img_q.put((msg.get("username") or "", svrid))
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=pump, daemon=True).start()
    try:
        while True:
            msg = await q.get()
            await ws.send_text(json.dumps(msg, ensure_ascii=False))
    except WebSocketDisconnect:
        pass
    finally:
        with _ws_lock:
            _ws_queues.discard(out_q)


def main() -> None:
    import uvicorn
    host = os.environ.get("WXHOOK_HOST", "127.0.0.1")
    port = int(os.environ.get("WXHOOK_PORT", "8765"))
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
