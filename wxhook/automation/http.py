# -*- coding: utf-8 -*-
"""wxhook.automation.http — 发 JSON 请求的统一出口（AI 接口、Webhook 共用）。"""
from __future__ import annotations


class HttpError(RuntimeError):
    """网络层失败：连不上、超时等。接口返回了错误状态码不算在这里，由调用方看 status。"""


def post_json(url: str, body: dict, headers: dict | None = None, timeout: float = 10.0) -> tuple[int, object]:
    """POST 一个 JSON，返回 (状态码, 响应体)：响应体是 JSON 就解析成字典，否则给原始文本。

    参数顺序是 (url, body, headers, timeout)：请求体在前、请求头在后。注入进来替换它的函数（测试、引擎里的钩子）
    必须保持同样的顺序，调用方也按这个顺序传——tests/test_transports.py 用本地 HTTP 服务核对过。
    """
    import httpx
    try:
        r = httpx.post(url, headers=headers, json=body, timeout=timeout)
    except httpx.HTTPError as e:
        raise HttpError("请求失败：%s: %s" % (type(e).__name__, e)) from e
    try:
        data = r.json()
    except ValueError:
        data = r.text
    return r.status_code, data


__all__ = ["HttpError", "post_json"]
