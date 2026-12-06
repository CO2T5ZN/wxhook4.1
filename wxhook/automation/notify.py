# -*- coding: utf-8 -*-
"""wxhook.automation.notify — 微信掉线检测与群机器人通知（企业微信 / 钉钉 Webhook）。

掉线的判定来源有两个，任一出现即算：
  · 连接器（research/gateway.py）在微信退出或崩溃时往 logs/gateway_status.txt 追加一行 "… detached reason=… crash=…"；
  · 微信主进程消失（wxenv.main_pid() 返回空）。
由引擎每 5 秒检查一次；同一段掉线只通知一次，恢复后再次掉线才会再通知。
"""
from __future__ import annotations

import os
import socket
import time

from .. import wxenv
from .http import HttpError, post_json

CHANNELS = ("wecom", "dingtalk")
CHANNEL_NAMES = {"wecom": "企业微信", "dingtalk": "钉钉"}
NOTIFY_GAP = 60.0          # 两次通知之间的最小间隔：微信反复崩溃重启时不刷屏


class NotifyError(RuntimeError):
    pass


WEBHOOK_PREFIXES = {"wecom": "https://qyapi.weixin.qq.com/cgi-bin/webhook/", "dingtalk": "https://oapi.dingtalk.com/robot/send"}


def check_webhook_url(channel: str, url: str) -> str:
    """校验并整理 Webhook 地址：填了就必须是对应渠道群机器人的地址（防止把两个渠道的地址填反），否则抛 ValueError。"""
    url = "" if url is None else url
    if not isinstance(url, str):
        raise ValueError("%s Webhook 地址必须是字符串" % CHANNEL_NAMES[channel])
    url = url.strip()
    if url and not url.startswith(WEBHOOK_PREFIXES[channel]):
        raise ValueError("%s Webhook 地址应以 %s 开头" % (CHANNEL_NAMES[channel], WEBHOOK_PREFIXES[channel]))
    return url


def build_payload(channel: str, text: str) -> dict:
    """群机器人文本消息的报文。两个渠道的文本格式恰好一样。"""
    if channel not in CHANNELS:
        raise NotifyError("不支持的提醒方式：%s" % channel)
    return {"msgtype": "text", "text": {"content": text}}


def send_webhook(channel: str, url: str, text: str, *, post=None, timeout: float = 10.0) -> dict:
    """发一条文本消息，返回接口响应；失败抛 NotifyError。"""
    post = post or post_json
    payload = build_payload(channel, text)
    try:
        status, data = post(url, payload, headers={"Content-Type": "application/json"}, timeout=timeout)
    except HttpError as e:
        raise NotifyError(str(e)) from e
    errcode = data.get("errcode") if isinstance(data, dict) else None
    if errcode not in (None, 0):          # 群机器人出错时通常仍是 200，错误码在响应体里
        raise NotifyError("接口返回错误 %s：%s" % (errcode, data.get("errmsg") or ""))
    if status >= 400:
        raise NotifyError("接口返回 HTTP %s：%s" % (status, str(data)[:200]))
    return data if isinstance(data, dict) else {"raw": data}


def offline_message(reason: str, now: float, host: str = "") -> str:
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    lines = ["wxhook 提醒：微信已掉线", "时间：%s" % when, "原因：%s" % reason,
             "自动回复和定时消息已暂停，请尽快重新登录微信。"]
    if host:
        lines.append("主机：%s" % host)
    return "\n".join(lines)


class OfflineNotifier:
    def __init__(self, store, audit, *, post=None, pid_of=wxenv.main_pid, status_path: str | None = None,
                 clock=time.time, host: str | None = None, gap: float = NOTIFY_GAP):
        self._store = store
        self._audit = audit
        self._post = post
        self._pid_of = pid_of
        self._status_path = status_path
        self._clock = clock
        self._host = host if host is not None else socket.gethostname()
        self._gap = gap
        self._primed = False            # 第一次检查只记初始状态，不通知（服务启动时微信本来就没开不算掉线）
        self._offline = False
        self._pos = None                # gateway_status.txt 读到的位置
        self._last_notified = float("-inf")

    # ---- 掉线判定 ----
    def _new_detached_lines(self) -> list:
        """gateway_status.txt 里新出现的 detached 行。启动之前的历史行不算。"""
        path = self._status_path
        if not path or not os.path.exists(path):
            return []
        size = os.path.getsize(path)
        if self._pos is None or size < self._pos:
            self._pos = size if self._pos is None else 0
            return []
        if size == self._pos:
            return []
        with open(path, "rb") as f:
            f.seek(self._pos)
            chunk = f.read()
        cut = chunk.rfind(b"\n") + 1          # 只处理完整的行
        if cut <= 0:
            return []
        self._pos += cut
        return [ln.decode("utf-8", "replace").strip() for ln in chunk[:cut].split(b"\n") if b"detached" in ln]

    def offline_reason(self) -> str | None:
        """当前是否掉线；掉线返回原因，正常返回 None。进程查询本身出错时按"未知"处理，不误报。"""
        lines = self._new_detached_lines()
        if lines:
            return "连接器报告：" + lines[-1]
        try:
            pid = self._pid_of()
        except Exception:  # noqa: BLE001 - 查不到进程状态时不下结论
            return None
        return None if pid else "微信主进程已退出"

    # ---- 周期检查 ----
    def check(self, now: float | None = None) -> dict | None:
        """引擎周期调用。返回本次掉线事件的摘要（没有新掉线返回 None）：
        {"reason", "since", "notified": {渠道: "ok" 或 错误原因}}。
        """
        now = self._clock() if now is None else now
        reason = self.offline_reason()
        first_check = not self._primed
        self._primed = True
        if reason is None:
            self._offline = False
            return None
        first_seen = not self._offline
        self._offline = True
        if first_check or not first_seen or now - self._last_notified < self._gap:
            return None
        self._last_notified = now
        cfg = self._store.get_setting("app")
        event = {"reason": reason, "since": now, "notified": {}}
        self._audit.log("offline", reason=reason)
        if not cfg.get("offline_notify"):
            return event
        event["notified"] = self.notify(cfg, reason, now)
        return event

    def notify(self, cfg: dict, reason: str, now: float | None = None) -> dict:
        """按设置里打开的渠道发通知，返回每个渠道的结果。"""
        now = self._clock() if now is None else now
        text = offline_message(reason, now, self._host)
        result = {}
        for ch in CHANNELS:
            url = (cfg.get("webhooks") or {}).get(ch) or ""
            if not (cfg.get("channels") or {}).get(ch) or not url:
                continue
            try:
                send_webhook(ch, url, text, post=self._post)
                result[ch] = "ok"
            except Exception as e:  # noqa: BLE001 - 一个渠道失败不影响另一个，也不抛给引擎
                result[ch] = str(e)
            self._audit.log("notify", channel=ch, ok=result[ch] == "ok", error=None if result[ch] == "ok" else result[ch])
        return result

    def send_test(self, channel: str, cfg: dict | None = None) -> dict:
        """发一条测试通知（界面上的"发送测试"），用的是已保存的 Webhook 地址。"""
        if channel not in CHANNELS:
            raise ValueError("提醒方式只能是 wecom 或 dingtalk")
        cfg = cfg or self._store.get_setting("app")
        url = (cfg.get("webhooks") or {}).get(channel) or ""
        if not url:
            raise ValueError("请先填写%s群机器人的 Webhook 地址" % CHANNEL_NAMES[channel])
        now = self._clock()
        text = "wxhook 测试消息：%s 通知通道可用。\n时间：%s" % (
            CHANNEL_NAMES[channel], time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)))
        return send_webhook(channel, url, text, post=self._post)


__all__ = ["OfflineNotifier", "NotifyError", "CHANNELS", "CHANNEL_NAMES", "build_payload", "send_webhook",
           "offline_message", "check_webhook_url"]
