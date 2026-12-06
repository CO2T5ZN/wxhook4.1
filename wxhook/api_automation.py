# -*- coding: utf-8 -*-
"""wxhook.api_automation — 自动化功能的 HTTP 接口：最近消息、自动回复、定时消息、软件设置。

逻辑都在 wxhook.automation 里，这里只做参数整理和状态码；引擎由 server.py 提供（get_engine，首次调用时创建并启动）。
参数不合法一律 400，detail 里是可以直接显示给用户的原因。
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .automation.ai import AIError, DEFAULT_PROMPT
from .automation.notify import CHANNEL_NAMES, NotifyError, check_webhook_url
from .automation.scheduler import validate_task
from .automation.store import TASK_STATUSES

_LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost", "testclient")


class AutoreplySettingsIn(BaseModel):
    enabled: Optional[bool] = Field(None, description="总开关：关闭后关键词回复和 AI 回复一并停止")
    scope: Optional[Literal["all", "group", "whitelist", "blacklist"]] = Field(
        None, description="回复范围：all 回复所有人 / group 回复所有群聊 / whitelist 只回复白名单 / blacklist 不回复黑名单")
    whitelist: Optional[list[str]] = Field(None, description="白名单：会话 ID 列表（私聊为对方 wxid，群聊为 xxx@chatroom）")
    blacklist: Optional[list[str]] = Field(None, description="黑名单：会话 ID 列表")
    keyword_enabled: Optional[bool] = Field(None, description="是否启用关键词回复")


class KeywordIn(BaseModel):
    keyword: str = Field(..., description="关键词：收到的消息里出现就回复（不区分大小写）")
    reply: str = Field(..., description="回复内容")


class AIIn(BaseModel):
    enabled: Optional[bool] = Field(None, description="是否启用 AI 回复（受自动回复总开关和回复范围约束）")
    base_url: Optional[str] = Field(None, description="API Base URL，填到版本号这一级，如 https://api.openai.com/v1")
    format: Optional[Literal["openai", "anthropic", "gemini"]] = Field(
        None, description="消息格式（接口协议）：openai 兼容 / anthropic / gemini")
    model: Optional[str] = Field(None, description="模型名称")
    api_key: Optional[str] = Field(None, description="API Key；不传表示保持原值")
    prompt: Optional[str] = Field(None, description="提示词（系统设定），空则恢复默认")


class TaskIn(BaseModel):
    run_at: float = Field(..., description="发送时刻：Unix 时间戳（秒）")
    text: Optional[str] = Field(None, description="文本正文")
    image_path: Optional[str] = Field(None, description="本地图片的完整路径")
    file_path: Optional[str] = Field(None, description="本地文件的完整路径")
    contacts: list[str] = Field(..., description="接收方的会话 ID：私聊填对方 wxid，群聊填 xxx@chatroom")


class SettingsIn(BaseModel):
    auto_download: Optional[bool] = Field(None, description="收到图片后自动下载清晰版本（中图）")
    offline_notify: Optional[bool] = Field(None, description="微信掉线时通过群机器人通知")
    channels: Optional[dict] = Field(None, description="提醒方式：{\"wecom\": 是否启用, \"dingtalk\": 是否启用}")
    webhooks: Optional[dict] = Field(None, description="Webhook 地址：{\"wecom\": 地址, \"dingtalk\": 地址}")


class NotifyTestIn(BaseModel):
    channel: Literal["wecom", "dingtalk"] = Field(..., description="提醒方式")
    url: Optional[str] = Field(None, description="要测试的 Webhook 地址；不传用已保存的")


def _is_local(request: Request) -> bool:
    return bool(request.client) and request.client.host in _LOCAL_HOSTS


def _mask(secret: str) -> str:
    return secret[:3] + "***" if len(secret) > 6 else "***"


def build_router(get_engine) -> APIRouter:
    """get_engine：返回 automation.Engine 的函数（调用时才解析，便于测试替换）。"""
    router = APIRouter()

    # ---- 消息面板 ----
    @router.get("/api/messages/recent", tags=["消息面板"], summary="最近消息",
                response_description="面板用的消息行，最新的在前")
    def recent_messages(limit: int = Query(50, ge=1, le=500, description="最多返回多少条"),
                        source: Literal["all", "group", "private"] = Query("all", description="来源：all 全部 / group 群聊 / private 单聊")):
        """服务启动后收到的消息（内存里保留最近 500 条）。每行字段：time、chat、chat_id、source（group / private）、
        sender、self（本机发出）、kind（text / image / file / voice / link / miniprogram / quote / system / …）、
        text、summary、desc、file_name、image{url, width, height}、svrid。
        图片的 url 指向 `GET /api/image`，本机刚发出的图片还没有服务器 ID，url 为空。
        """
        eng = get_engine()
        rows = eng.recent.list(limit=limit, source=source, name=eng.names.name)
        return {"count": len(rows), "messages": rows}

    # ---- 自动回复：设置 ----
    @router.get("/api/autoreply/settings", tags=["自动回复"], summary="自动回复设置")
    def get_autoreply():
        """总开关、回复范围、黑白名单、关键词回复开关。"""
        return get_engine().store.get_setting("autoreply")

    @router.put("/api/autoreply/settings", tags=["自动回复"], summary="保存自动回复设置")
    def put_autoreply(req: AutoreplySettingsIn):
        """只改传进来的字段。回复范围四选一，关键词回复和 AI 回复都受它约束。"""
        try:
            return get_engine().store.update_autoreply(req.model_dump(exclude_none=True))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    # ---- 自动回复：关键词 ----
    @router.get("/api/autoreply/keywords", tags=["自动回复"], summary="关键词列表")
    def list_keywords():
        """按添加顺序返回。"""
        kws = get_engine().store.list_keywords()
        return {"count": len(kws), "keywords": kws}

    @router.post("/api/autoreply/keywords", tags=["自动回复"], summary="添加关键词")
    def add_keyword(req: KeywordIn):
        """添加一条规则：收到的消息里出现关键词就回复对应内容（不区分大小写；多条命中取最早添加的）。"""
        try:
            kw = get_engine().store.add_keyword(req.keyword, req.reply)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"ok": True, "keyword": kw}

    @router.put("/api/autoreply/keywords/{keyword_id}", tags=["自动回复"], summary="修改关键词")
    def update_keyword(keyword_id: int, req: KeywordIn):
        try:
            return {"ok": True, "keyword": get_engine().store.update_keyword(keyword_id, req.keyword, req.reply)}
        except KeyError:
            raise HTTPException(status_code=404, detail="关键词不存在") from None
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @router.delete("/api/autoreply/keywords/{keyword_id}", tags=["自动回复"], summary="删除关键词")
    def delete_keyword(keyword_id: int):
        if not get_engine().store.delete_keyword(keyword_id):
            raise HTTPException(status_code=404, detail="关键词不存在")
        return {"ok": True, "deleted": True}

    # ---- 自动回复：AI ----
    @router.get("/api/autoreply/ai", tags=["自动回复"], summary="AI 回复设置")
    def get_ai(request: Request):
        """AI 接口配置，另带内置的默认提示词 default_prompt（界面"恢复默认"用）。
        只有本机请求能看到完整的 API Key，其它来源只返回打码后的值。"""
        cfg = get_engine().store.get_setting("ai")
        if cfg.get("api_key") and not _is_local(request):
            cfg["api_key"] = _mask(cfg["api_key"])
        return {**cfg, "default_prompt": DEFAULT_PROMPT}

    @router.put("/api/autoreply/ai", tags=["自动回复"], summary="保存 AI 回复设置")
    def put_ai(req: AIIn):
        """只改传进来的字段。开启前必须把 Base URL、模型、API Key 填齐。"""
        try:
            return get_engine().store.update_ai(req.model_dump(exclude_none=True))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @router.post("/api/autoreply/ai/test", tags=["自动回复"], summary="测试 AI 连接")
    def test_ai(req: Optional[AIIn] = None):
        """用请求里的配置（不传就用已保存的）问模型一句话，返回它的回答；连不上返回 502。"""
        cfg = get_engine().store.get_setting("ai")
        if req is not None:
            cfg = {**cfg, **req.model_dump(exclude_none=True)}
        try:
            reply = get_engine().ai_client(cfg).test()
        except AIError as e:
            raise HTTPException(status_code=502, detail=str(e)) from e
        return {"ok": True, "reply": reply}

    # ---- 定时消息 ----
    @router.get("/api/schedule/tasks", tags=["定时消息"], summary="定时任务列表",
                response_description="按定时时间从近到远")
    def list_tasks(status: Optional[str] = Query(None, description="只看某一种：pending / running / done / failed / cancelled"),
                   limit: int = Query(200, ge=1, le=1000, description="最多返回多少条")):
        """一次性任务。状态：pending 待执行 / running 执行中 / done 已完成 / failed 执行失败（一个都没发）/ cancelled 已取消。
        counts 是各状态的联系人数：total / sent / failed / pending（未发完）。
        """
        if status is not None and status not in TASK_STATUSES:
            raise HTTPException(status_code=400, detail="状态只能是 %s" % " / ".join(TASK_STATUSES))
        tasks = get_engine().store.list_tasks(status, limit)
        return {"count": len(tasks), "tasks": tasks}

    @router.post("/api/schedule/tasks", tags=["定时消息"], summary="创建定时任务")
    def create_task(req: TaskIn):
        """创建一次性任务。到点后按联系人逐个入队，每个联系人按 文本 → 图片 → 文件 分别发送。
        定时时间必须晚于现在；图片 / 文件填本机路径，创建时会检查是否存在。
        """
        eng = get_engine()
        try:
            run_at, text, image, file, ids = validate_task(req.run_at, req.text, req.image_path, req.file_path, req.contacts)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        contacts = [{"wxid": w, "name": eng.names.name(w) or w} for w in ids]
        return {"ok": True, "task": eng.store.create_task(run_at, text, image, file, contacts)}

    @router.get("/api/schedule/tasks/{task_id}", tags=["定时消息"], summary="任务详情与逐联系人结果")
    def get_task(task_id: int):
        """任务信息加 results（按发送顺序）。每个联系人：state（pending / sending / sent / failed / skipped）、
        parts（已入队的每条消息：类型、队列号、状态、失败原因）、error（整体失败原因）。
        """
        eng = get_engine()
        task = eng.store.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        task["results"] = eng.store.list_results(task_id)
        return task

    @router.post("/api/schedule/tasks/{task_id}/cancel", tags=["定时消息"], summary="取消任务")
    def cancel_task(task_id: int):
        """只有待执行的任务可以取消；已经开始发送的返回 409。"""
        try:
            return {"ok": True, "task": get_engine().scheduler.cancel(task_id)}
        except KeyError:
            raise HTTPException(status_code=404, detail="任务不存在") from None
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    # ---- 软件设置 ----
    @router.get("/api/settings", tags=["软件设置"], summary="软件设置")
    def get_settings():
        """收到图片后自动下载、掉线通知开关、提醒方式与 Webhook 地址。"""
        return get_engine().store.get_setting("app")

    @router.put("/api/settings", tags=["软件设置"], summary="保存软件设置")
    def put_settings(req: SettingsIn):
        """只改传进来的字段。打开某个提醒方式前必须先填它的 Webhook 地址。"""
        eng = get_engine()
        try:
            settings = eng.store.update_app(req.model_dump(exclude_none=True))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        eng.invalidate_image_config()      # 自动下载的取值可能变了：让引擎尽快同步给网关
        return {"ok": True, "settings": settings}

    @router.post("/api/settings/notify/test", tags=["软件设置"], summary="发送测试通知")
    def test_notify(req: NotifyTestIn):
        """往群机器人发一条测试消息。地址可以先测再保存；发送失败返回 502。"""
        eng = get_engine()
        cfg = eng.store.get_setting("app")
        if req.url is not None:
            try:
                cfg["webhooks"][req.channel] = check_webhook_url(req.channel, req.url)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e
        try:
            response = eng.notifier.send_test(req.channel, cfg)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except NotifyError as e:
            raise HTTPException(status_code=502, detail="%s通知发送失败：%s" % (CHANNEL_NAMES[req.channel], e)) from e
        return {"ok": True, "response": response}

    # ---- 流水账 ----
    @router.get("/api/automation/log", tags=["软件设置"], summary="最近的自动化记录", include_in_schema=True)
    def automation_log(limit: int = Query(100, ge=1, le=500, description="最多返回多少条")):
        """自动回复、定时任务、掉线通知的动作记录（logs/automation.jsonl 的末尾若干条，旧的在前）。"""
        events = get_engine().audit.tail(limit)
        return {"count": len(events), "events": events}

    return router
