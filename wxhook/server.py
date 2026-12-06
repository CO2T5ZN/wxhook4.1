# -*- coding: utf-8 -*-
r"""wxhook.server — HTTP + WebSocket 服务（FastAPI）。

运行：python -m wxhook.server  （默认 127.0.0.1:8765；可用环境变量 WXHOOK_HOST/WXHOOK_PORT 修改）
      启动时默认禁用微信升级器保护 hook 版本（WXHOOK_BLOCK_UPDATE=0 关闭；改 Program Files 下
      文件需管理员权限，普通权限会打印失败原因不阻塞服务）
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
  GET  /docs                       Swagger 接口文档（静态资源随包本地托管在 /docs/static，不走 CDN）

自动化（逻辑在 wxhook.automation，接口在 wxhook.api_automation；由服务启动时的 lifespan 启停）：
  GET  /api/messages/recent        最近消息（面板展示字段）
  GET/PUT  /api/autoreply/settings、/api/autoreply/keywords[/{id}]、/api/autoreply/ai，POST /api/autoreply/ai/test
                                   自动回复：总开关、回复范围、黑白名单、关键词规则、AI 回复
  GET/POST /api/schedule/tasks，GET /api/schedule/tasks/{id}，POST …/{id}/cancel   定时消息（一次性任务）
  GET/PUT  /api/settings，POST /api/settings/notify/test   收到图片后自动下载、微信掉线通知（企微 / 钉钉 Webhook）

跨来源访问：浏览器端（客户端界面）只放行 http://localhost:5173（开发）和 app://wxhook（打包后），
需要别的来源用环境变量 WXHOOK_CORS_ORIGINS 追加（逗号分隔）。
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import sys
import threading
import time
import traceback
from contextlib import asynccontextmanager
from typing import Optional, Union

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html, swagger_ui_default_parameters
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db as dbmod
from . import keys as keysmod
from . import wxenv
from .api_automation import build_router
from .client import GatewayClient, GatewayError
from .files import FileError
from .images import ImageError, VARIANTS
from .parser import TYPE_IMAGE
from .sendqueue import QueueLeaseError

# 数据目录（logs/）：开发时是仓库根；打包成 exe 后由客户端以 WXHOOK_APP_DIR 传入（可写目录），
# 静态资源 STATIC_DIR 仍从包内取。
ROOT = os.environ.get("WXHOOK_APP_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

TAGS_METADATA = [
    {"name": "运行状态", "description": "微信主进程 / 数据目录 / 数据库密钥 / 网关状态。"},
    {"name": "通讯录", "description": "联系人与群聊查询（读本地解密库，需要数据库密钥）。"},
    {"name": "消息发送", "description": "发文本 / 文件 / 图片 / 引用回复。全部进入全局发送队列并自动限速"
     "（同会话连续发随机间隔 1~2 秒、跨会话 3~4 秒），入队即返回排队号 `{id, position}`，"
     "发送结果用「发送队列」接口查询。`to` 统一填会话 ID：私聊为对方 wxid，群聊为 `xxx@chatroom`。"},
    {"name": "发送队列", "description": "查询发送队列：排队中 / 发送中 / 已发 / 失败（含原因）。"},
    {"name": "图片", "description": "按需保存或直接获取图片（微信私有 wxgf 自动转 jpg），以及收图自动补下载中图、自动落盘开关。"},
    {"name": "文件", "description": "按需保存文件消息（仅微信里已下载过的文件，明文缓存）。"},
    {"name": "消息面板", "description": "最近收到的消息：服务启动后开始记录，内存里保留最近 500 条，字段已按面板展示整理。"},
    {"name": "自动回复", "description": "总开关、回复范围与黑白名单、关键词规则、AI 回复。只处理收到的文本类消息，"
     "同一会话 3 秒内不重复回复；命中关键词优先用关键词回复，其余消息才交给 AI。"},
    {"name": "定时消息", "description": "一次性任务：到点后按联系人逐个入队，每个联系人按 文本 → 图片 → 文件 分别发送，"
     "结果可按联系人查看。到点时服务没开，24 小时内补发。"},
    {"name": "软件设置", "description": "收到图片后自动下载；微信掉线通知（企业微信 / 钉钉群机器人 Webhook）。"},
]

_client: Optional[GatewayClient] = None
_storage: Optional[str] = None
_lock = threading.Lock()
_engine = None
_engine_lock = threading.Lock()


def get_client() -> GatewayClient:
    global _client
    with _lock:
        if _client is None:
            _client = GatewayClient(ROOT, _storage_root(), persist_queue=True)   # 常驻进程：发送队列落盘，重启后接着发
        return _client


def get_engine():
    """自动化引擎（首次调用时创建并启动）。数据目录读不到会抛 wxenv.StorageError，由接口的异常处理器回 503。"""
    global _engine
    with _engine_lock:
        if _engine is None:
            from .automation.engine import Engine
            from .automation.store import Store
            logs = os.path.join(ROOT, "logs")
            eng = Engine(get_client(), Store(os.path.join(logs, "automation.db")), logs_dir=logs)
            eng.start()
            _engine = eng
        return _engine


@asynccontextmanager
async def _lifespan(_app):
    global _engine
    try:
        get_engine()
    except Exception as e:  # noqa: BLE001 - 引擎起不来（比如数据目录读不到）不挡接口：状态查询仍可用，之后调接口时会再试
        print("[automation] 自动化引擎未启动（%s: %s）" % (type(e).__name__, e), file=sys.stderr, flush=True)
    yield
    eng, _engine = _engine, None
    if eng is not None:
        eng.stop()


def cors_origins() -> list:
    """允许跨来源访问的来源：客户端界面（开发时的 Vite 地址、打包后的自定义协议），可用环境变量追加。"""
    extra = [o.strip() for o in os.environ.get("WXHOOK_CORS_ORIGINS", "").split(",") if o.strip()]
    return ["http://localhost:5173", "app://wxhook"] + extra


app = FastAPI(
    title="wxhook — 微信消息收发接口",
    version="0.1.0",
    description="微信 Windows **4.1.12.55** 的纯 hook 消息收发接口：HTTP 发送、WebSocket 实时接收。\n\n"
                "- 消息收发由微信自身完成，不模拟点击、不做屏幕识别。\n"
                "- 发送全部进入全局队列并自动限速，入队即返回排队号，结果用 `/api/queue` 查询。\n"
                "- 实时接收走 WebSocket **`/ws/messages`**（推送解析后的收发消息事件，不在下方 HTTP 接口列表中）。\n"
                "- 前提：微信已登录且网关已 attach（`research/gateway.py`）。读本地库的接口（通讯录 / 按需保存）需要数据库密钥。",
    openapi_tags=TAGS_METADATA,
    docs_url=None,     # /docs 改为下面的自定义路由：Swagger UI 静态资源本地托管，不走 CDN
    redoc_url=None,    # ReDoc 页面仍会从 CDN 加载脚本，国内访问很慢，默认不提供
    lifespan=_lifespan,
)
class _UnhandledErrors:
    """接住接口里没被处理的异常，回 JSON 的 500（纯 ASGI，不经过 BaseHTTPMiddleware 的消息转发）。

    框架默认的 500 是纯文本，而且不带跨来源响应头——界面只能看到"连不上网关"，看不出是网关自己出错了
    （2026-12-05 AI 测试接口的 TypeError 就是这样被误报的）。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def _send(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception as e:  # noqa: BLE001 - 兜底：任何未处理的异常都不能让连接被直接断开
            if started:
                raise                # 响应头已经发出去了，改不成 500
            traceback.print_exc()
            response = JSONResponse(status_code=500, content={"detail": "网关处理出错（%s）：%s" % (type(e).__name__, e)})
            await response(scope, receive, send)


# 顺序不能反：Starlette 里后登记的中间件在最外层。先登记兜底、再登记跨来源，兜底返回的响应才会经过
# 跨来源中间件补上响应头，界面才读得到原因（tests/test_server_errors.py 核对）。
app.add_middleware(_UnhandledErrors)
app.add_middleware(CORSMiddleware, allow_origins=cors_origins(),
                   allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"], allow_headers=["*"])

app.include_router(build_router(lambda: get_engine()))

app.mount("/docs/static", StaticFiles(directory=os.path.join(STATIC_DIR, "swagger-ui")), name="swagger_static")


@app.get("/docs", include_in_schema=False)
def swagger_ui():
    """Swagger 接口文档。脚本和样式来自 wxhook/static/swagger-ui（版本与来源见该目录的 VERSION.txt）。"""
    return get_swagger_ui_html(openapi_url=app.openapi_url, title=app.title + " - Swagger UI",
                               swagger_js_url="/docs/static/swagger-ui-bundle.js",
                               swagger_css_url="/docs/static/swagger-ui.css",
                               swagger_favicon_url="/docs/static/favicon-32x32.png",
                               swagger_ui_parameters=swagger_ui_default_parameters)


@app.exception_handler(wxenv.StorageError)
def _storage_error_handler(request, exc: wxenv.StorageError):
    return JSONResponse(status_code=503, content={"ok": False, "error": str(exc)})


@app.exception_handler(QueueLeaseError)
def _queue_lease_error_handler(request, exc: QueueLeaseError):
    return JSONResponse(status_code=503, content={"ok": False, "error": str(exc)})


def _storage_root() -> str:
    global _storage
    if _storage is None:
        _storage = wxenv.storage_root()
    return _storage


class SendTextRequest(BaseModel):
    to: str = Field(..., description="会话 ID：私聊填对方 wxid，群聊填 xxx@chatroom")
    text: str = Field(..., description="文本正文")
    at: Optional[list] = Field(None, description="要 @ 的群成员 wxid 列表（仅群聊有意义）")
    allow_group: bool = Field(True, description="是否允许群聊发送；False 时向群发送会报错")


class SendMediaRequest(BaseModel):
    to: str = Field(..., description="会话 ID：私聊填对方 wxid，群聊填 xxx@chatroom")
    path: str = Field(..., description="本地文件的完整路径")
    name: Optional[str] = Field(None, description="显示的文件名，默认取路径末段")
    allow_group: bool = Field(True, description="是否允许群聊发送；False 时向群发送会报错")


class SendQuoteRequest(BaseModel):
    to: str = Field(..., description="会话 ID：私聊填对方 wxid，群聊填 xxx@chatroom")
    text: str = Field(..., description="回复正文")
    refer: Union[dict, str, int] = Field(..., description="被引用消息：svrid（自动查本地库）/ WS 事件字典 / "
                                                          "自备字段字典（至少含 svrid、sender、content、create_s、source）")
    allow_group: bool = Field(True, description="是否允许群聊发送；False 时向群发送会报错")


class ImageSaveRequest(BaseModel):
    to: str = Field(..., description="会话 ID：私聊填对方 wxid，群聊填 xxx@chatroom")
    svrid: Union[str, int] = Field(..., description="图片消息的服务器 ID（接收事件里的 svrid）")
    variant: str = Field("best", description="清晰度：best 自动选最佳 / hd 高清 / mid 中图 / thumb 缩略图 / all 全部变体")
    wait: float = Field(0.0, description="消息还没写进解密副本 / 图片还没下载时最多等待的秒数")
    out_dir: Optional[str] = Field(None, description="保存目录；不给存 images/<会话>/，给了直接存该目录（文件名 <svrid>_<变体>.<扩展名>）")


class FileSaveRequest(BaseModel):
    to: str = Field(..., description="会话 ID：私聊填对方 wxid，群聊填 xxx@chatroom")
    svrid: Union[str, int] = Field(..., description="文件消息的服务器 ID（接收事件里的 svrid）")
    out_dir: Optional[str] = Field(None, description="保存目录；不给存 files/<会话>/，给了直接存该目录（保留原始文件名，重名自动加 (N)）")
    wait: float = Field(0.0, description="消息还没写进解密副本时最多等待的秒数")


class ImageConfigRequest(BaseModel):
    auto: int = Field(1, description="收图自动补下载：0 只留微信自下的缩略图；1 收到图片自动补发中图下载（默认开）")
    autosave: Optional[bool] = Field(None, description="收到图片是否自动保存到 images/<会话>/（默认关；不传则保持原值）")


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


@app.get("/api/status", tags=["运行状态"], summary="运行状态",
         response_description="微信进程 / 数据目录 / 密钥 / 网关状态")
def status():
    """返回微信主进程 PID、数据目录、数据库密钥进度（已解出/总数）、网关结果文件是否存在、当前 wxid 与适配版本。

    数据目录读不到时 `storage_error` 给出设置环境变量 `WXHOOK_STORAGE` 的引导（此接口本身仍返回 200）。
    `db_keys_verified` 是 `[仍能解密的密钥数, 数据目录里的库数]`（每次现算，核对不了为 null）；
    `queue` 是发送队列里排队中 / 发送中的条数（队列还没建过为 null）；`automation` 表示自动化引擎是否在运行。
    """
    logs = os.path.join(ROOT, "logs")
    storage = storage_err = None
    try:
        storage = _storage_root()
    except wxenv.StorageError as e:
        storage_err = str(e)
    self_wxid = wxenv.wxid_of(storage) if storage else ""
    solved = total = 0
    verified = None
    keymap_path = os.path.join(dbmod.keys_dir(ROOT, self_wxid), "dbkeys_map.json") if self_wxid else ""
    if self_wxid and os.path.exists(keymap_path):
        with open(keymap_path, encoding="utf-8") as f:
            m = json.load(f)
        total = len(m)
        solved = sum(1 for v in m.values() if v.get("key"))
        try:
            pages = dict(keysmod.load_db_pages(storage))
            verified = [len(keysmod.valid_key_map(keymap_path, pages)), len(pages)]
        except Exception:  # noqa: BLE001 - 核对不了就不给这一项，不影响状态查询
            verified = None
    queue_info = None
    if _client is not None:         # 发送队列已经建过了才看，不为状态查询去建队列
        try:
            snap = _client.queue().snapshot()
            queue_info = {"queued": len(snap["queued"]), "running": len(snap["running"])}
        except Exception:  # noqa: BLE001
            queue_info = None
    return {"weixin_pid": wxenv.main_pid(), "storage_root": storage, "storage_error": storage_err,
            "gateway_results_file": os.path.exists(os.path.join(logs, "gateway_result.jsonl")),
            "db_keys": f"{solved}/{total}", "db_keys_verified": verified, "self_wxid": self_wxid,
            "dll_version": "4.1.12.55", "queue": queue_info,
            "automation": bool(_engine is not None and _engine.running)}


@app.get("/api/contacts", tags=["通讯录"], summary="联系人查询",
         response_description="联系人列表与数量")
def contacts(query: str = Query("", description="过滤关键字（wxid / 昵称 / 备注），空则返回全部")):
    """按 wxid / 昵称 / 备注模糊过滤联系人；`query` 为空返回全部。读本地解密库，需要数据库密钥。"""
    c = get_client()
    lst = c.contacts.find(query) if query else c.contacts.contacts()
    return {"count": len(lst), "contacts": [ct.to_dict() for ct in lst]}


@app.get("/api/chatrooms", tags=["通讯录"], summary="群列表及成员",
         response_description="群聊列表（含成员）")
def chatrooms():
    """返回所有群聊及其成员。读本地解密库，需要数据库密钥。"""
    return {"count": 0, "chatrooms": [r.to_dict() for r in get_client().contacts.chatrooms(with_members=True)]}


@app.post("/api/send/text", tags=["消息发送"], summary="发送文本",
          response_description="排队号 {ok, queued, id, position}")
def send_text(req: SendTextRequest):
    """发送文本（私聊 / 群聊，可 @ 指定成员）。进入全局发送队列并自动限速，入队即返回 `{id, position}`；发送结果用 `GET /api/queue?id=` 查询。"""
    return {"ok": True, "queued": True, **get_client().send_text(req.to, req.text, req.at, allow_group=req.allow_group)}


@app.post("/api/send/file", tags=["消息发送"], summary="发送文件",
          response_description="排队号 {ok, queued, id, position}")
def send_file(req: SendMediaRequest):
    """发送本地文件（私聊 / 群聊，支持中文文件名）。进入全局发送队列，入队即返回 `{id, position}`；上传 CDN 由微信自身完成。"""
    return {"ok": True, "queued": True, **get_client().send_file(req.to, req.path, req.name, allow_group=req.allow_group)}


@app.post("/api/send/image", tags=["消息发送"], summary="发送图片",
          response_description="排队号 {ok, queued, id, position}")
def send_image(req: SendMediaRequest):
    """发送本地图片（私聊 / 群聊）。进入全局发送队列，入队即返回 `{id, position}`；缩略 / 压缩 / 上传由微信自身完成。"""
    return {"ok": True, "queued": True, **get_client().send_image(req.to, req.path, req.name, allow_group=req.allow_group)}


@app.post("/api/send/quote", tags=["消息发送"], summary="发送引用回复",
          response_description="排队号 {ok, queued, id, position}")
def send_quote(req: SendQuoteRequest):
    """发引用回复（引用任意一条消息回复，文本 / 图片 / 文件都能引用）。进入全局发送队列，入队即返回 `{id, position}`。

    `refer` 只需被引用消息的 svrid（自动查本地库补齐），也可传 WS 事件字典或自备字段字典。
    """
    return {"ok": True, "queued": True, **get_client().send_quote(req.to, req.text, req.refer, allow_group=req.allow_group)}


@app.get("/api/queue", tags=["发送队列"], summary="查询发送队列",
         response_description="单条状态或全队列快照")
def queue_status(id: str = Query(None, description="排队号；带上查单条，不带看全队列")):
    """查询发送队列：带 `id` 查单条（state：queued 排队中 / running 发送中 / sent 已发 / failed 失败，失败带 error），不带 `id` 看全队列。

    队列落在 logs/send_queue.db：服务重启后没发完的条目继续发送；重启时正发到一半的条目标成 failed（error 说明未自动重发），
    重启前的条目也能按 `id` 查到。
    """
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


@app.post("/api/file/save", tags=["文件"], summary="按需保存文件",
          response_description="保存结果 {ok, file:{path, name, size, …}}")
def save_file(req: FileSaveRequest):
    """按需保存文件消息：定位微信缓存里已下载的文件，拷贝到指定目录并返回路径。

    文件默认不落盘（只有事件推送）；仅支持微信里已下载过的文件，缓存里没有时返回 404（提示先在界面上点一次下载）。
    """
    try:
        return {"ok": True, "file": get_client().fetch_file(req.to, req.svrid, req.out_dir, req.wait)}
    except FileError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except GatewayError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@app.post("/api/image/save", tags=["图片"], summary="按需保存图片",
          response_description="保存结果 {ok, images:[{path, variant, format, size, md5, …}]}")
def save_image(req: ImageSaveRequest):
    """把一条图片消息解密保存成普通图片文件，返回本地路径（微信私有 wxgf 格式自动转 jpg）。

    清晰度可选 best / hd / mid / thumb / all；给 `out_dir` 直接存该目录，不给存 `images/<会话>/`。
    """
    return {"ok": True, "images": _save_image(req.to, req.svrid, req.variant, req.wait, req.out_dir)}


def _image_config(auto: Optional[int]):
    try:
        return get_client().image_config(auto)
    except GatewayError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@app.get("/api/image/config", tags=["图片"], summary="查询图片配置",
         response_description="当前图片配置 {auto, autosave}")
def get_image_config():
    """查询收图行为：`auto` 是否自动补下载中图（0 关 / 1 开），`autosave` 收到图片是否自动落盘（默认关）。"""
    return {"auto": _image_config(None).get("auto"), "autosave": IMAGE_AUTOSAVE}


@app.post("/api/image/config", tags=["图片"], summary="设置图片配置",
          response_description="设置后的配置 {ok, config:{auto, autosave}}")
def set_image_config(req: ImageConfigRequest):
    """设置收图行为：`auto`=0 只留微信自下的缩略图 / 1 自动补发中图下载（默认开）；`autosave` 控制收到图片是否自动保存到 `images/<会话>/`（默认关）。"""
    if req.auto not in (0, 1):
        raise HTTPException(status_code=400, detail="auto must be 0 (thumb only) or 1 (auto mid download)")
    global IMAGE_AUTOSAVE
    if req.autosave is not None:
        IMAGE_AUTOSAVE = bool(req.autosave)
    return {"ok": True, "config": {"auto": _image_config(req.auto).get("auto"), "autosave": IMAGE_AUTOSAVE}}


@app.get("/api/image", tags=["图片"], summary="直接获取图片文件",
         response_description="图片文件内容（按格式返回对应 image/* 媒体类型）")
def get_image(to: str = Query(..., description="会话 ID"),
              svrid: str = Query(..., description="图片消息的服务器 ID"),
              variant: str = Query("best", description="清晰度：best / hd / mid / thumb"),
              wait: float = Query(0.0, description="图片未下载时最多等待的秒数")):
    """与 `/api/image/save` 相同，但直接返回图片文件内容（而非保存路径）。"""
    imgs = _save_image(to, svrid, variant, wait)
    return FileResponse(imgs[0]["path"], media_type=_MEDIA.get(imgs[0]["format"], "application/octet-stream"))


@app.websocket("/ws/messages")
async def ws_messages(ws: WebSocket):
    """实时消息推送（WebSocket，不在 Swagger HTTP 列表中）。

    连接后持续推送解析后的收发消息事件（JSON），字段含：
    direction(in/out)、username、is_group、sender、type、subtype、kind、text、
    at_users / at_all / at_me、quote{…}、image{cdn_*_url, aes_key, md5, …}、file{name, size, …}、
    svrid、create_time、status、raw_content、msg_source。
    开启 autosave 时另推 {"type":"image", svrid, path, …} 图片落盘事件。
    """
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
    if os.environ.get("WXHOOK_BLOCK_UPDATE", "1") != "0":   # 启动默认禁用微信升级器，保护 hook 版本
        from .updateblock import block_update
        for line in block_update():
            print(f"[updateblock] {line}", flush=True)
    host = os.environ.get("WXHOOK_HOST", "127.0.0.1")
    port = int(os.environ.get("WXHOOK_PORT", "8765"))
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
