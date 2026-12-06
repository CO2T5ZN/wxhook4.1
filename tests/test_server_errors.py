# -*- coding: utf-8 -*-
"""tests/test_server_errors.py — 接口里没被接住的异常要回"带跨来源头的 JSON 500"。

框架默认的 500 是纯文本且没有跨来源响应头，浏览器把它当成跨来源失败，界面只能报"连不上网关"
（2026-12-05 AI 测试接口的 TypeError 就是这样被误报的）。两个用例都不碰自动化引擎。
"""
import os
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wxhook import server  # noqa: E402


def _remove_test_routes():
    for item in list(server.app.router.routes):
        if getattr(item, "path", None) == "/_test/boom":
            server.app.router.routes.remove(item)


def test_unhandled_exception_is_a_json_500_with_cors_headers():
    @server.app.get("/_test/boom")
    def _boom():
        raise TypeError("Header value must be str or bytes, not list")

    try:
        # raise_server_exceptions 保持默认 True：没有兜底的话异常会直接抛到测试里，用例就失败了
        r = TestClient(server.app).get("/_test/boom", headers={"Origin": "app://wxhook"})
        assert r.status_code == 500
        assert r.json()["detail"] == "网关处理出错（TypeError）：Header value must be str or bytes, not list"
        assert r.headers["access-control-allow-origin"] == "app://wxhook"      # 界面所在的来源读得到响应
        assert r.headers["content-type"].startswith("application/json")
    finally:
        _remove_test_routes()


def test_handled_errors_are_unchanged():
    """已经被接口处理的错误（参数不合法、找不到路由）照旧，不受兜底影响。"""
    client = TestClient(server.app)
    r = client.put("/api/autoreply/ai", json={"format": "grpc"}, headers={"Origin": "app://wxhook"})
    assert r.status_code == 422 and r.headers["access-control-allow-origin"] == "app://wxhook"
    r = client.get("/api/no/such/route")
    assert r.status_code == 404 and r.json()["detail"] == "Not Found"
