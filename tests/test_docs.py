# -*- coding: utf-8 -*-
"""tests/test_docs.py — /docs 的 Swagger 静态资源本地托管（不走 CDN）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from wxhook import server  # noqa: E402


def test_docs_page_uses_local_assets():
    """/docs 页面引用本地 /docs/static 资源，不再出现 CDN 地址。"""
    html = TestClient(server.app).get("/docs").text
    assert "cdn.jsdelivr.net" not in html
    assert "/docs/static/swagger-ui-bundle.js" in html
    assert "/docs/static/swagger-ui.css" in html
    assert "/openapi.json" in html


def test_docs_static_assets_served():
    """三个静态文件都能取到、内容对得上，大文件完整送达。"""
    client = TestClient(server.app)
    for name, marker in (("swagger-ui-bundle.js", b"swagger-ui-bundle.js.LICENSE.txt"),
                         ("swagger-ui.css", b".swagger-ui"),
                         ("favicon-32x32.png", b"\x89PNG")):
        r = client.get("/docs/static/" + name)
        assert r.status_code == 200, name
        assert marker in r.content[:4096], name
    local = os.path.join(server.STATIC_DIR, "swagger-ui", "swagger-ui-bundle.js")
    assert len(client.get("/docs/static/swagger-ui-bundle.js").content) == os.path.getsize(local)


def test_redoc_disabled_and_openapi_still_there():
    """/redoc 关掉（它的脚本仍走 CDN），/openapi.json 保留。"""
    client = TestClient(server.app)
    assert client.get("/redoc").status_code == 404
    r = client.get("/openapi.json")
    assert r.status_code == 200 and r.json()["openapi"].startswith("3.")
