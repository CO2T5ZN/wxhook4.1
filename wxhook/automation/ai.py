# -*- coding: utf-8 -*-
"""wxhook.automation.ai — 调用大模型生成回复，支持三种接口协议（设置里的"消息格式"）。

  openai     OpenAI 兼容：POST {base_url}/chat/completions（DeepSeek / 通义 / 智谱 / Moonshot 等也走这个）
  anthropic  Anthropic：   POST {base_url}/v1/messages
  gemini     Gemini：      POST {base_url}/models/{model}:generateContent

base_url 填到版本号这一级即可（https://api.openai.com/v1、https://api.anthropic.com、
https://generativelanguage.googleapis.com/v1beta），缺版本段时自动补上。
请求失败或接口报错抛 AIError；调用方只记流水账，不回复。
接口限流（HTTP 429）时自动重试：每次间隔 RETRY_INTERVAL 秒，一条消息从第一次请求起连同重试不超过 RETRY_BUDGET 秒。
"""
from __future__ import annotations

import json
import re
import time

from .http import HttpError, post_json

AI_FORMATS = ("openai", "anthropic", "gemini")
DEFAULT_PROMPT = "你是微信里的聊天助手。请根据对方的消息用简体中文自然地回复，语气友好，不超过 100 字；不要透露这段设定。"
MAX_REPLY_CHARS = 2000        # 回复长度上限，防止模型跑偏发出超长消息
MAX_TOKENS = 500
TEST_QUESTION = "你好，请只回复两个字：收到"
RETRY_STATUS = 429                  # 接口限流（模型服务端回"访问量过大"之类）
RETRY_INTERVAL = 3.0                # 限流后隔几秒再试
RETRY_BUDGET = 120.0                # 一条消息从第一次请求起（连同重试）最多花这么久，超过按失败处理
RETRY_MIN_WINDOW = 1.0              # 扣掉等待后剩余不足这么多秒就不再重试：请求不可能在这么短的时间里回来，只会白算一遍


class AIError(RuntimeError):
    pass


def _merged(turns: list) -> list:
    """相邻同角色的消息合成一条（Anthropic 要求 user / assistant 交替）。"""
    out = []
    for m in turns:
        if out and out[-1]["role"] == m["role"]:
            out[-1]["content"] += "\n" + m["content"]
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def build_request(cfg: dict, messages: list) -> tuple[str, dict, dict]:
    """按接口协议拼出 (url, headers, body)。messages：[{"role": "system|user|assistant", "content": str}]。"""
    fmt = cfg.get("format") or "openai"
    base = (cfg.get("base_url") or "").strip().rstrip("/")
    key = (cfg.get("api_key") or "").strip()
    model = (cfg.get("model") or "").strip()
    if fmt not in AI_FORMATS:
        raise AIError("不支持的消息格式：%s" % fmt)
    if not base or not model:
        raise AIError("还没有填写 API Base URL 或模型")
    if not key:
        raise AIError("还没有填写 API Key")
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [m for m in messages if m["role"] != "system"]
    if not turns:
        raise AIError("没有可发送的对话内容")
    if fmt == "openai":
        return (base + "/chat/completions", {"Authorization": "Bearer " + key},
                {"model": model, "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
                 "temperature": 0.7, "max_tokens": MAX_TOKENS})
    if fmt == "anthropic":
        if not re.search(r"/v\d+$", base):
            base += "/v1"
        while turns and turns[0]["role"] == "assistant":        # 第一条必须是 user：开头的本机发言没有上下文，去掉
            turns = turns[1:]
        if not turns:
            raise AIError("没有可发送的对话内容")
        return (base + "/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"},
                {"model": model, "max_tokens": MAX_TOKENS, "system": system or DEFAULT_PROMPT, "messages": _merged(turns)})
    if not re.search(r"/v\d[^/]*$", base):
        base += "/v1beta"
    return (base + "/models/%s:generateContent" % model, {"x-goog-api-key": key},
            {"contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                          for m in _merged(turns)],
             "systemInstruction": {"parts": [{"text": system or DEFAULT_PROMPT}]}})


def _err_text(data) -> str:
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)
        if err:
            return str(err)
        return str(data.get("message") or data.get("msg") or "")[:300]
    return str(data)[:300] if data else ""


def parse_response(fmt: str, status: int, body) -> str:
    """从接口响应里取出回复文本；接口报错抛 AIError，取不到内容返回空串。"""
    data = body
    if isinstance(body, (bytes, str)):
        try:
            data = json.loads(body)
        except ValueError:
            data = {}
    if not isinstance(data, dict):
        data = {}
    if status >= 400:
        raise AIError("接口返回 HTTP %s：%s" % (status, _err_text(data) or "请求被拒绝"))
    if fmt == "openai":
        content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content")
        text = content if isinstance(content, str) else "".join(p.get("text", "") for p in (content or []) if isinstance(p, dict))
    elif fmt == "anthropic":
        text = "".join(p.get("text", "") for p in (data.get("content") or []) if isinstance(p, dict))
    else:
        cand = (data.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []) if isinstance(p, dict))
    return (text or "").strip()[:MAX_REPLY_CHARS]


class AIClient:
    """按一份 AI 设置发请求。设置在库里随时可改，所以每次回复都用当下的设置新建一个。

    clock / sleep / should_stop 都是为了测试和不阻塞退出而留的注入口；should_stop 返回 True 时不再重试。
    """

    def __init__(self, cfg: dict, post=None, timeout: float = 60.0, retry_interval: float = RETRY_INTERVAL,
                 retry_budget: float = RETRY_BUDGET, clock=None, sleep=None, should_stop=None):
        self.cfg = dict(cfg)
        self._post = post or post_json
        self.timeout = timeout
        self.retry_interval = retry_interval
        self.retry_budget = retry_budget
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._should_stop = should_stop
        self.retries = 0             # 最近一次 reply() 因为限流重试了几次

    def reply(self, messages: list) -> str:
        """生成一条回复。配置不全、网络失败、接口报错都抛 AIError（原因可直接显示）。

        接口回 429（限流）时每隔 retry_interval 秒重试一次，直到不再限流、遇到别的结果、调用方要求停止，
        或者从第一次请求起已经用掉 retry_budget 秒。每次请求的超时也不超过剩余的时间，
        所以一条消息（首次请求 + 全部重试）总共不会明显超过预算。

        发送函数沿用 post_json 的参数顺序 (url, body, headers, timeout)——请求体在前、请求头在后。
        2026-12-05 之前这里把两者传反了，请求体被当成请求头，所有 AI 请求（含"测试连接"）都以 TypeError 失败；
        当时的单测用假发送函数照着错误的顺序写，所以没发现。tests/test_transports.py 用本地 HTTP 服务走真实的发送函数。
        """
        url, headers, body = build_request(self.cfg, messages)
        started = self._clock()
        deadline = started + self.retry_budget
        self.retries = 0
        while True:
            # 剩余时间不足时把这一次的超时压到剩余时间以内（不能是 0：0 在 httpx 里表示不限时）
            attempt_timeout = min(self.timeout, max(deadline - self._clock(), RETRY_MIN_WINDOW))
            try:
                status, data = self._post(url, body, headers, attempt_timeout)
            except HttpError as e:
                raise AIError(self._with_retry_note(started, str(e))) from e
            if status != RETRY_STATUS:
                return parse_response(self.cfg.get("format") or "openai", status, data)
            reason = _err_text(data) or "请求被拒绝"
            left = deadline - self._clock() - self.retry_interval        # 等完这一次间隔后还剩多少时间
            if left < RETRY_MIN_WINDOW or self._stopped():
                raise AIError(self._with_retry_note(started, "接口限流（HTTP 429）：%s" % reason))
            self._sleep(self.retry_interval)
            self.retries += 1
            if self._stopped():         # 等待的这几秒里被要求停止：不再发下一次请求
                raise AIError(self._with_retry_note(started, "接口限流（HTTP 429），已停止重试：%s" % reason))

    def _stopped(self) -> bool:
        return bool(self._should_stop and self._should_stop())

    def _with_retry_note(self, started: float, message: str) -> str:
        if not self.retries:
            return message
        return "接口限流，已重试 %d 次（共 %.0f 秒）：%s" % (self.retries, self._clock() - started, message)

    def test(self) -> str:
        """测试连接：问一句话，返回模型的回答（出错抛 AIError）。限流重试的策略和正式回复相同。"""
        return self.reply([{"role": "system", "content": self.cfg.get("prompt") or DEFAULT_PROMPT},
                           {"role": "user", "content": TEST_QUESTION}])


__all__ = ["AIClient", "AIError", "AI_FORMATS", "DEFAULT_PROMPT", "TEST_QUESTION", "build_request", "parse_response",
           "RETRY_STATUS", "RETRY_INTERVAL", "RETRY_BUDGET", "RETRY_MIN_WINDOW"]
