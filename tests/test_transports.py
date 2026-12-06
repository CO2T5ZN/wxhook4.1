# -*- coding: utf-8 -*-
"""tests/test_transports.py — 真实发送函数（wxhook.automation.http.post_json）的端到端核对。

起一个本地 HTTP 服务充当 AI 接口 / 群机器人，检查它实际收到的路径、请求头、请求体。
其它测试里的假发送函数只是照着签名写的：调用方和签名一旦对不上（2026-12-05 AI 请求把请求头和请求体传反了，
所有 AI 请求都报 TypeError），只有走真实发送函数才能发现。全部打本机回环地址，不访问外网。
"""
import json
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClock  # noqa: E402
from wxhook.api_automation import build_router  # noqa: E402
from wxhook.automation import ai, notify  # noqa: E402

CFG = {"enabled": True, "base_url": "", "format": "openai", "model": "m-test", "api_key": "sk-test", "prompt": "你是助手"}
OPENAI_OK = {"choices": [{"message": {"content": "收到"}}]}


class Recorder(BaseHTTPRequestHandler):
    """把收到的 POST 记到 server.requests，按 server.respond 的设定回 JSON。"""

    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.requests.append({"path": self.path, "headers": dict(self.headers.items()), "json": json.loads(raw)})
        status, body = self.server.respond()
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def server(monkeypatch):
    # 本机可能设了代理：回环地址必须直连，否则请求会被发给代理
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    srv.requests = []
    srv.response = (200, OPENAI_OK)
    srv.respond = lambda: srv.response
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _cfg(server, fmt="openai", base=None):
    base = base if base is not None else "http://127.0.0.1:%d" % server.server_port
    return dict(CFG, format=fmt, base_url=base)


def _base(server, suffix=""):
    return "http://127.0.0.1:%d%s" % (server.server_port, suffix)


def test_openai_request_reaches_the_server_as_expected(server):
    assert ai.AIClient(_cfg(server, base=_base(server, "/v1"))).test() == "收到"
    (req,) = server.requests
    assert req["path"] == "/v1/chat/completions"
    assert req["headers"]["Authorization"] == "Bearer sk-test"                 # 请求头是请求头
    assert all(isinstance(v, str) for v in req["headers"].values())
    assert req["json"]["model"] == "m-test" and req["json"]["max_tokens"] == ai.MAX_TOKENS   # 请求体是请求体
    assert [m["role"] for m in req["json"]["messages"]] == ["system", "user"]
    assert req["json"]["messages"][1]["content"] == ai.TEST_QUESTION and req["json"]["messages"][0]["content"] == "你是助手"


def test_anthropic_and_gemini_formats(server):
    server.response = (200, {"content": [{"type": "text", "text": "收到"}]})
    assert ai.AIClient(_cfg(server, "anthropic")).test() == "收到"
    req = server.requests[-1]
    assert req["path"] == "/v1/messages"                                       # 地址没带版本号时自动补
    assert req["headers"]["x-api-key"] == "sk-test" and req["headers"]["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in req["headers"] and req["json"]["max_tokens"] == ai.MAX_TOKENS

    server.response = (200, {"candidates": [{"content": {"parts": [{"text": "收到"}]}}]})
    assert ai.AIClient(_cfg(server, "gemini")).test() == "收到"
    req = server.requests[-1]
    assert req["path"] == "/v1beta/models/m-test:generateContent"
    assert req["headers"]["x-goog-api-key"] == "sk-test" and "Authorization" not in req["headers"]
    assert req["json"]["contents"][0]["parts"][0]["text"] == ai.TEST_QUESTION


def test_interface_errors_become_readable_ai_errors(server):
    server.response = (401, {"error": {"message": "Incorrect API key"}})
    with pytest.raises(ai.AIError, match="401.*Incorrect API key"):
        ai.AIClient(_cfg(server, base=_base(server, "/v1"))).test()


def test_unreachable_endpoint_becomes_ai_error():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                                                                  # 这个端口上没有任何服务
    cfg = _cfg(None, base="http://127.0.0.1:%d" % port)
    with pytest.raises(ai.AIError, match="请求失败"):
        ai.AIClient(cfg).test()


def test_webhook_payload_reaches_the_server(server):
    url = "http://127.0.0.1:%d/cgi-bin/webhook/send?key=abc" % server.server_port
    server.response = (200, {"errcode": 0, "errmsg": "ok"})
    assert notify.send_webhook("wecom", url, "微信已掉线")["errcode"] == 0
    (req,) = server.requests
    assert req["path"] == "/cgi-bin/webhook/send?key=abc"
    assert req["json"] == {"msgtype": "text", "text": {"content": "微信已掉线"}}
    assert req["headers"]["Content-Type"] == "application/json"
    server.response = (200, {"errcode": 93000, "errmsg": "invalid webhook url"})
    with pytest.raises(notify.NotifyError, match="93000"):
        notify.send_webhook("wecom", url, "再发一次")


def test_test_connection_endpoint_with_real_transport(server):
    """接口层 → 引擎 → AIClient → post_json → 本地 HTTP 服务，整条链路不替换任何一环。"""
    cfg = _cfg(server, base=_base(server, "/v1"))
    engine = SimpleNamespace(store=SimpleNamespace(get_setting=lambda key: dict(cfg)), ai_client=lambda c: ai.AIClient(c))
    app = FastAPI()
    app.include_router(build_router(lambda: engine))
    r = TestClient(app).post("/api/autoreply/ai/test")
    assert r.status_code == 200 and r.json() == {"ok": True, "reply": "收到"}
    assert server.requests[-1]["headers"]["Authorization"] == "Bearer sk-test"


def test_rate_limit_response_is_retried_with_the_real_transport(server):
    """本地服务先回真实的 429 再回 200：走 httpx 的那次请求要被认出是限流并重发。等待用假时钟，测试不用真等 3 秒。"""
    clock, sleeps = FakeClock(), []
    replies = iter([(429, {"error": {"message": "该模型当前访问量过大"}}), (200, OPENAI_OK)])
    server.respond = lambda: next(replies)

    def sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds)
    client = ai.AIClient(_cfg(server, base=_base(server, "/v1")), clock=clock, sleep=sleep)   # 不注入 post：走真实的 post_json
    assert client.test() == "收到"
    assert sleeps == [ai.RETRY_INTERVAL] and client.retries == 1 and len(server.requests) == 2
    assert all(req["headers"]["Authorization"] == "Bearer sk-test" and req["json"]["model"] == "m-test" for req in server.requests)
