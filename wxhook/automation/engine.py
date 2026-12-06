# -*- coding: utf-8 -*-
"""wxhook.automation.engine — 把自动回复、定时任务、掉线检测、最近消息缓冲跑在后台线程里。

两条线程：
  事件线程  跟随 logs/gateway_events.jsonl（client.iter_events），每条消息先过自动回复规则，再进最近消息缓冲；
  定时线程  每 0.5 秒推进定时任务；每 5 秒做一次掉线检测，并把"收到图片后自动下载"的设置同步给网关；
            每 5 分钟刷新一次联系人显示名。
由 wxhook.server 的 lifespan 创建和停止。任何一块出错都只打印，不让线程退出。
"""
from __future__ import annotations

import os
import sys
import threading
import time

from .. import wxenv
from .ai import AIClient
from .audit import AuditLog
from .autoreply import AutoReply
from .notify import OfflineNotifier
from .recent import NameResolver, RecentMessages
from .scheduler import Scheduler

CHECK_EVERY = 10          # 每 10 个 tick（5 秒）做一次掉线检测和设置同步


class Engine:
    TICK = 0.5

    def __init__(self, client, store, *, logs_dir: str, audit: AuditLog | None = None, clock=time.time, sleep=time.sleep,
                 pid_of=wxenv.main_pid, ai_post=None, hook_post=None, tick: float = TICK, ai_workers: int = 3):
        """client：GatewayClient（测试里换成假对象）。ai_post / hook_post：可替换的 HTTP 函数（测试用）。"""
        self.client = client
        self.store = store
        self.logs_dir = logs_dir
        self._clock = clock
        self._sleep = sleep
        self._tick = tick
        self.audit = audit or AuditLog(os.path.join(logs_dir, "automation.jsonl"), clock=clock)
        self.recent = RecentMessages(clock=clock)
        self.names = NameResolver(client, clock=clock)
        self.autoreply = AutoReply(store, client, recent=self.recent, names=self.names, audit=self.audit,
                                   clock=clock, ai_client=self.ai_client, workers=ai_workers)
        self.scheduler = Scheduler(store, client, self.audit, clock=clock)
        self.notifier = OfflineNotifier(store, self.audit, post=hook_post, pid_of=pid_of, clock=clock,
                                        status_path=os.path.join(logs_dir, "gateway_status.txt"))
        self._stop = True
        self._threads: list = []
        self._ai_post = ai_post
        self._img_applied = None       # 已经同步给网关的"自动下载图片"取值
        self._img_syncing = False      # 有一次同步还在进行
        self._img_error = None

    # ---- 生命周期 ----
    def start(self) -> None:
        if not self._stop:
            return
        self._stop = False
        self.autoreply.start()
        for target, name in ((self._events, "wxhook-automation-events"), (self._loop, "wxhook-automation-tick")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop = True
        self.autoreply.stop()
        for t in self._threads:
            t.join(timeout=3)          # 事件线程每 0.2 秒看一次停止标志，正常情况下马上退出
        self._threads = []

    @property
    def running(self) -> bool:
        return not self._stop

    # ---- 线程体 ----
    def _events(self) -> None:
        while not self._stop:
            try:
                # from_end=True：只看启动之后到达的消息，不回放旧消息（回放会造成重复自动回复）
                for msg in self.client.iter_events(follow=True, from_end=True, should_stop=lambda: self._stop):
                    if self._stop:
                        return
                    self.on_event(msg)
                return
            except Exception as e:  # noqa: BLE001 - 事件文件读不了：等一下重新跟随
                self._log("消息事件流读取失败（%s: %s），1 秒后重新跟随" % (type(e).__name__, e))
                self._sleep(1.0)

    def on_event(self, msg: dict) -> None:
        """一条消息事件：先判自动回复（此时上下文里还不含这条消息），再进最近消息缓冲。"""
        try:
            self.autoreply.handle(msg)
        except Exception as e:  # noqa: BLE001
            self._log("自动回复处理出错（%s: %s）" % (type(e).__name__, e))
        self.recent.add(msg)

    def _loop(self) -> None:
        n = 0
        while not self._stop:
            try:
                self.scheduler.tick()
            except Exception as e:  # noqa: BLE001
                self._log("定时任务推进出错（%s: %s）" % (type(e).__name__, e))
            if n % CHECK_EVERY == 0:
                try:
                    self.notifier.check()
                except Exception as e:  # noqa: BLE001
                    self._log("掉线检测出错（%s: %s）" % (type(e).__name__, e))
                self.apply_image_config()
                if n % (CHECK_EVERY * 60) == 0:
                    self.names.refresh()
            n += 1
            self._sleep(self._tick)

    # ---- 设置同步 ----
    def apply_image_config(self) -> bool:
        """把"收到图片后自动下载"同步给网关，返回当前是否已同步。

        RPC 放在后台线程里做：网关还没 attach 时一次 RPC 要等到超时（15 秒），不能让定时线程跟着等。
        上一次同步没结束就不重复发起。
        """
        want = 1 if self.store.get_setting("app").get("auto_download") else 0
        if self._img_applied == want:
            return True
        if not self._img_syncing:
            self._img_syncing = True
            threading.Thread(target=self._sync_image_config, args=(want,), name="wxhook-automation-imgcfg", daemon=True).start()
        return False

    def _sync_image_config(self, want: int) -> None:
        try:
            self.client.image_config(want)
        except Exception as e:  # noqa: BLE001 - 网关还没 attach / 没响应：定时线程下一轮会再试
            if self._img_error != str(e):
                self._img_error = str(e)
                self._log("图片自动下载设置还没同步给网关（%s: %s），稍后重试" % (type(e).__name__, e))
        else:
            self._img_applied, self._img_error = want, None
        finally:
            self._img_syncing = False

    def invalidate_image_config(self) -> None:
        """设置改了：让定时线程在下一个周期把新值同步给网关。"""
        self._img_applied = None

    def ai_client(self, cfg: dict, **options) -> AIClient:
        """按一份 AI 设置建调用客户端。HTTP 函数取引擎里可注入的那个（测试里不会发真实请求）；
        options 原样交给 AIClient（自动回复会传 should_stop）。"""
        return AIClient(cfg, post=self._ai_post, **options)

    def _log(self, message: str) -> None:
        print("[automation] %s" % message, file=sys.stderr, flush=True)


__all__ = ["Engine"]
