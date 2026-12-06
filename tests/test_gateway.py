# -*- coding: utf-8 -*-
"""tests/test_gateway.py — 连接器启动脚本（research/gateway.py）的参数解析与启动分支。

frida 设备换成假对象，日志目录指到临时路径：不连微信、不写项目的 logs/。
假脚本在 load() 时把预设的消息投给 on_message，随后模拟微信退出（detached）让主循环立即结束。
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

KEY_A = "aa" * 32
KEY_B = "bb" * 32
PAGE_A = b"\x00" * 4096
PAGE_B = b"\x11" * 4096


def _load():
    spec = importlib.util.spec_from_file_location("wxhook_gateway_under_test", os.path.join(ROOT, "research", "gateway.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeScript:
    def __init__(self, h):
        self.h = h
        self.on_message = None

    def on(self, event, cb):
        assert event == "message"
        self.on_message = cb

    def load(self):
        for msg in self.h.feed:
            self.on_message(msg, None)
        self.h.after_load()


class _FakeSession:
    def __init__(self, h):
        self.h = h
        self.on_detached = None
        self.detached = False

    def on(self, event, cb):
        assert event == "detached"
        self.on_detached = cb

    def create_script(self, src):
        self.h.script = _FakeScript(self.h)
        return self.h.script

    def detach(self):
        self.detached = True


class _FakeDevice:
    def __init__(self, h):
        self.h = h

    def attach(self, pid):
        self.h.attached_pid = pid
        self.h.session = _FakeSession(self.h)
        return self.h.session


class _Harness:
    """把 gateway.main() 的外部依赖全部换成假的，并记录被调用过的微信进程操作。"""

    def __init__(self, monkeypatch, tmp_path, *args, cached=None):
        self.gw = _load()
        self.calls = []
        self.feed = []                 # script.load() 时依次投递给 on_message 的消息
        self.session = self.script = None
        self.attached_pid = None
        gw, wx = self.gw, self.gw.wxenv
        monkeypatch.setattr(gw, "ROOT", str(tmp_path))
        monkeypatch.setattr(gw, "LOGS", str(tmp_path / "logs"))
        monkeypatch.setattr(gw.sys, "argv", ["gateway.py", *args])
        Path(tmp_path, "research").mkdir()
        Path(tmp_path, "research", "gateway.js").write_text("// 假的注入脚本", encoding="utf-8")
        monkeypatch.setattr(wx, "storage_root", lambda: str(tmp_path / "storage"))
        monkeypatch.setattr(wx, "wxid_of", lambda storage: "wxid_test")
        monkeypatch.setattr(wx, "kill_weixin", lambda wait=10.0: self.calls.append("kill_weixin"))
        monkeypatch.setattr(wx, "launch", lambda exe=None: self.calls.append("launch"))
        monkeypatch.setattr(wx, "wait_main_ready", lambda timeout=30.0: self.calls.append("wait_main_ready") or 4321)
        monkeypatch.setattr(wx, "click_login", lambda pid, timeout=60.0: self.calls.append("click_login") or False)
        monkeypatch.setattr(wx, "ensure_running", lambda exe=None, login_timeout=60.0: self.calls.append("ensure_running") or 2468)
        monkeypatch.setattr(gw.keysmod, "load_db_pages", lambda s: [("a.db", PAGE_A), ("b.db", PAGE_B)])
        self.cached = dict(cached or {})

        def load_valid_keys(root, wxid, pages):
            os.makedirs(gw.dbmod.keys_dir(root, wxid), exist_ok=True)     # 与真实实现一致：目录由它建好
            return dict(self.cached), None
        monkeypatch.setattr(gw.keysmod, "load_valid_keys", load_valid_keys)
        monkeypatch.setattr(gw.dbmod, "verify_key",
                            lambda page1, key: (page1 is PAGE_A and key.hex() == KEY_A) or (page1 is PAGE_B and key.hex() == KEY_B))
        monkeypatch.setattr(gw.frida, "get_local_device", lambda: _FakeDevice(self))

    def weixin_exits(self):
        self.session.on_detached("process-replaced", None)


def test_parse_args(monkeypatch):
    gw = _load()
    parse = gw._parse_args
    assert parse([]) == ("auto", 86400, None, False)
    assert parse(["auto", "0"]) == ("auto", 0, None, False)
    assert parse(["--no-restart", "auto", "0"]) == ("auto", 0, None, True)      # 开关写在前面也不能占掉位置参数
    assert parse(["auto", "0", "--no-restart"]) == ("auto", 0, None, True)
    assert parse(["attach:123", "--exe", r"D:\Weixin\Weixin.exe"]) == ("attach:123", 86400, r"D:\Weixin\Weixin.exe", False)
    assert parse([r"D:\Weixin\Weixin.exe"]) == (r"D:\Weixin\Weixin.exe", 86400, None, False)
    with pytest.raises(SystemExit):
        parse(["--exe"])


def test_launch_exe(monkeypatch):
    gw = _load()
    assert gw._launch_exe("auto", "E") == "E"
    assert gw._launch_exe(r"C:\green\Weixin.exe", "E") == r"C:\green\Weixin.exe"


def test_no_restart_reports_need_key_and_leaves_weixin_alone(monkeypatch, tmp_path, capsys):
    h = _Harness(monkeypatch, tmp_path, "auto", "0", "--no-restart")
    with pytest.raises(SystemExit) as e:
        h.gw.main()
    assert e.value.code == 3
    assert h.calls == [] and h.session is None             # 没杀、没拉起、没注入
    assert "NEED_KEY wxid=wxid_test solved=0/2" in capsys.readouterr().out
    assert not (tmp_path / "logs" / "gateway_status.txt").exists()


def test_without_no_restart_relaunches_weixin_to_capture_keys(monkeypatch, tmp_path, capsys):
    h = _Harness(monkeypatch, tmp_path, "auto", "0")
    h.after_load = h.weixin_exits
    h.gw.main()
    assert h.calls == ["kill_weixin", "launch", "wait_main_ready", "click_login"]
    out = capsys.readouterr().out
    steps = [ln.split("] ", 1)[1] for ln in out.splitlines() if "] STEP " in ln]
    assert steps == ["STEP closed", "STEP launched pid=4321", "STEP waiting-login pid=4321", "STEP login ok=False"]


def test_cached_keys_are_reused_without_relaunch(monkeypatch, tmp_path, capsys):
    h = _Harness(monkeypatch, tmp_path, "auto", "0", cached={"a.db": {"key": KEY_A}})
    h.after_load = h.weixin_exits
    h.gw.main()
    assert h.calls == ["ensure_running"] and h.attached_pid == 2468     # 有可用缓存：不杀微信
    assert "attached pid=2468 storage=%s keys=1/2" % (tmp_path / "storage") in capsys.readouterr().out
    assert (tmp_path / "logs" / "gateway.pid").read_text(encoding="utf-8") == "2468"


def test_key_progress_goes_to_stdout_and_cache(monkeypatch, tmp_path, capsys):
    h = _Harness(monkeypatch, tmp_path, "auto", "0")
    h.feed = [
        {"type": "send", "payload": {"t": "key", "key": "cc" * 32}},                  # 哪个库都解不开
        {"type": "send", "payload": {"t": "key", "key": KEY_A}},
        {"type": "send", "payload": {"t": "trace", "event": "x"}},
        {"type": "send", "payload": {"t": "msg", "kind": "text", "direction": "in"}},
        {"type": "error", "description": "脚本出错"},
    ]
    h.after_load = h.weixin_exits
    h.gw.main()
    out = capsys.readouterr().out
    assert "KEY a.db %s" % KEY_A in out
    assert out.count("SOLVED") == 1 and "SOLVED 1/2" in out            # 每解出一个库报一次进度
    assert "traces=1 keys=2 solved=1/2" in out
    assert "message: {'type': 'error'" in out and "DETACHED reason=process-replaced" in out
    cached = json.loads((tmp_path / "logs" / "keys" / "wxid_test" / "dbkeys_map.json").read_text(encoding="utf-8"))
    assert list(cached) == ["a.db"] and cached["a.db"]["key"] == KEY_A
    assert "detached reason=process-replaced" in (tmp_path / "logs" / "gateway_status.txt").read_text(encoding="utf-8")
    events = [json.loads(x) for x in (tmp_path / "logs" / "gateway_events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e["kind"] for e in events] == ["text"]
    assert "wall" in json.loads((tmp_path / "logs" / "gateway_trace.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert not h.session.detached                              # 微信自己退出的，不再调 detach
