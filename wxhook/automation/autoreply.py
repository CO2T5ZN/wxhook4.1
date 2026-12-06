# -*- coding: utf-8 -*-
"""wxhook.automation.autoreply — 收到消息后的自动回复：总开关 → 回复范围 → 关键词 → AI。

  · 只处理收到的文本类消息（文本、引用回复的正文）；本机发出的、系统和撤回消息不处理；
  · 回复范围四选一：所有人 / 所有群聊 / 只回复白名单 / 不回复黑名单，关键词和 AI 都受它约束；
  · 关键词"包含即命中"（不区分大小写），多条命中取最早添加的；命中了就不再走 AI；
  · 其余消息交给 AI（需要开启并配置好），AI 回复带该会话最近 10 条、30 分钟内的上下文；
  · 同一会话 3 秒内不重复回复；AI 生成期间同一会话的新消息不再触发，避免连续调用、连续刷屏。

回复都通过发送队列（sender.send_text → {"id", "position"}），这里不等发送结果。
关键词回复在引擎线程里直接入队；AI 调用有网络延迟，放到工作线程里做，不挡定时任务和掉线检测。
"""
from __future__ import annotations

import queue
import threading
import time

from .ai import AIClient, DEFAULT_PROMPT

COOLDOWN = 3.0                  # 同一会话两次回复的最小间隔（秒）
CONTEXT_LIMIT = 10              # AI 回复参考的上下文条数
CONTEXT_MAX_AGE = 1800.0        # 上下文只取这么多秒以内的
TRIGGER_KINDS = ("text", "quote")


def in_scope(scope: str, chat: str, whitelist=(), blacklist=()) -> bool:
    """会话是否在回复范围内。私聊按对方 wxid、群聊按群 ID 匹配名单。"""
    if scope == "all":
        return True
    if scope == "group":
        return chat.endswith("@chatroom")
    if scope == "whitelist":
        return chat in set(whitelist)
    if scope == "blacklist":
        return chat not in set(blacklist)
    return False


class AutoReply:
    def __init__(self, store, sender, *, recent, names, audit, clock=time.time, ai_post=None, ai_client=None, workers: int = 3):
        """sender：有 send_text(会话, 文本) 的对象（GatewayClient）。
        ai_client：按 AI 设置建调用客户端的函数（引擎提供，HTTP 函数在引擎里统一注入）；没给就用 ai_post 现建。
        workers=0 时 AI 调用在当前线程同步完成。"""
        self._store = store
        self._sender = sender
        self._recent = recent
        self._names = names
        self._audit = audit
        self._clock = clock
        # ai_client(设置, **选项)：选项目前只有 should_stop（服务停止时让限流重试立刻停下）
        self._make_client = ai_client or (lambda cfg, **options: AIClient(cfg, post=ai_post, **options))
        self._worker_count = workers
        self._lock = threading.Lock()
        self._last: dict = {}            # 会话 → 上次回复入队的时刻
        self._pending: set = set()       # 正在生成 AI 回复的会话
        self._jobs: queue.Queue = queue.Queue()
        self._workers: list = []
        self._stopping = threading.Event()
        self.cooldown = COOLDOWN

    # ---- 线程 ----
    def start(self) -> None:
        if self._workers or not self._worker_count:
            return
        self._stopping.clear()
        for i in range(self._worker_count):
            t = threading.Thread(target=self._work, name="wxhook-ai-%d" % i, daemon=True)
            t.start()
            self._workers.append(t)

    def stop(self) -> None:
        self._stopping.set()             # 正在等限流重试的线程看到后不再重试，也不会再把回复发出去
        for _ in self._workers:
            self._jobs.put(None)
        for t in self._workers:
            t.join(timeout=2)
        self._workers = []

    # ---- 判定 ----
    def match_keyword(self, text: str) -> dict | None:
        """命中的关键词规则（不区分大小写的包含匹配，多条命中取最早添加的）。"""
        low = text.lower()
        return next((r for r in self._store.list_keywords() if r["keyword"].lower() in low), None)

    def _content_of(self, msg: dict) -> str:
        """给大模型看的消息文本：群聊里带上发言人，私聊就是正文。"""
        text = (msg.get("text") or "").strip()
        if (msg.get("username") or "").endswith("@chatroom") and msg.get("direction") == "in":
            who = self._names.name(msg.get("sender") or "") or msg.get("sender") or ""
            if who:
                text = "%s: %s" % (who, text)
        return text

    def handle(self, msg: dict) -> str:
        """一条消息事件进来，返回走了哪个分支：ignored / disabled / out_of_scope / cooldown /
        keyword / ai_busy / ai / no_rule。"""
        if msg.get("direction") != "in" or msg.get("kind") not in TRIGGER_KINDS:
            return "ignored"
        settings = self._store.get_setting("autoreply")
        if not settings.get("enabled"):
            return "disabled"
        chat = msg.get("username") or ""
        text = (msg.get("text") or "").strip()
        if not chat or not text:
            return "ignored"
        if not in_scope(settings.get("scope"), chat, settings.get("whitelist"), settings.get("blacklist")):
            return "out_of_scope"
        if settings.get("keyword_enabled"):
            rule = self.match_keyword(text)
            if rule:
                sent = self._send("keyword", chat, rule["reply"], msg, rule_id=rule["id"])
                return "keyword" if isinstance(sent, dict) else sent
        ai = self._store.get_setting("ai")
        if not ai.get("enabled"):
            return "no_rule"
        now = self._clock()
        trigger = {"role": "user", "content": self._content_of(msg)}
        context = self._recent.context(chat, limit=CONTEXT_LIMIT, max_age=CONTEXT_MAX_AGE, now=now,
                                       content_of=self._content_of)
        job = (chat, trigger, context, msg.get("sender") or "")
        if not self._worker_count:
            self._run_job(job)
            return "ai"
        with self._lock:
            if chat in self._pending:
                return "ai_busy"
            self._pending.add(chat)
        self._jobs.put(job)
        return "ai"

    def _send(self, rule: str, chat: str, reply: str, msg: dict, **extra):
        """回复入队：成功返回 {"id", "position"}，冷却期内返回 "cooldown"，入队失败返回 "error"（只记流水账，不抛）。"""
        now = self._clock()
        with self._lock:
            if now - self._last.get(chat, float("-inf")) < self.cooldown:
                return "cooldown"
        base = {"rule": rule, "chat": chat, "sender": msg.get("sender") or "",
                "incoming": (msg.get("text") or "")[:200], "reply": reply, **extra}
        try:
            r = self._sender.send_text(chat, reply)
        except Exception as e:  # noqa: BLE001 - 网关没连上、队列库被占用等：记下来，下一条消息还会再试
            self._audit.log("autoreply", status="error", error="%s: %s" % (type(e).__name__, e), **base)
            return "error"
        with self._lock:
            self._last[chat] = self._clock()
        self._audit.log("autoreply", status="queued", queue_id=r.get("id"), **base)
        return r

    # ---- AI ----
    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            self._run_job(job)

    def _run_job(self, job: tuple) -> None:
        """一次 AI 回复：出错只记流水账，不能让调用方（工作线程或引擎线程）拿到异常。"""
        chat = job[0]
        try:
            self._ai_reply(*job)
        except Exception as e:  # noqa: BLE001
            self._audit.log("autoreply", rule="ai", chat=chat, status="error", error="%s: %s" % (type(e).__name__, e))
        finally:
            with self._lock:
                self._pending.discard(chat)

    def _ai_reply(self, chat: str, trigger: dict, context: list, sender: str) -> None:
        cfg = self._store.get_setting("ai")
        if not cfg.get("enabled"):          # 排队期间被关掉了
            return
        messages = [{"role": "system", "content": cfg.get("prompt") or DEFAULT_PROMPT}, *context, trigger]
        client = self._make_client(cfg, should_stop=self._stopping.is_set)
        reply = client.reply(messages)
        retries = getattr(client, "retries", 0)
        base = {"sender": sender, "incoming": trigger["content"][:200]}
        if not reply:
            self._audit.log("autoreply", rule="ai", chat=chat, status="empty", retries=retries, **base)
            return
        # 接口限流时可能等了一两分钟：这期间用户关掉了 AI 回复、改了回复范围，或者服务正在停止，就不发了
        if self._stopping.is_set() or not self._ai_allowed(chat):
            self._audit.log("autoreply", rule="ai", chat=chat, status="skipped", retries=retries, reply=reply[:200],
                            reason="等回复期间自动回复被关闭、回复范围变了，或服务正在停止", **base)
            return
        self._send("ai", chat, reply, {"sender": sender, "text": trigger["content"]},
                   **({"retries": retries} if retries else {}))     # 流水账里记下重试了几次，便于解释回复为什么慢

    def _ai_allowed(self, chat: str) -> bool:
        """此刻这条会话还该不该由 AI 回复：总开关、AI 开关、回复范围都还要成立。"""
        settings = self._store.get_setting("autoreply")
        return (bool(settings.get("enabled")) and bool(self._store.get_setting("ai").get("enabled"))
                and in_scope(settings.get("scope"), chat, settings.get("whitelist"), settings.get("blacklist")))


__all__ = ["AutoReply", "in_scope", "COOLDOWN", "TRIGGER_KINDS"]
