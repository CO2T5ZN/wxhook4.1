# -*- coding: utf-8 -*-
"""tests/fakes.py — 测试共用的替身对象（不连微信、不写项目的 logs/）。"""
import collections
import itertools
import queue
import time
from types import SimpleNamespace


class FakeClient:
    """GatewayClient 的替身：记录入队的内容，队列结果按脚本给出。

    outcomes：依次给每次入队的结果（"sent" / "failed" / "queued"），用完后用 default_outcome。
    "queued" 的条目停在排队中，由测试调用 finish(队列号, 结果) 改状态，模拟发送队列线程。
    """

    def __init__(self):
        self.sent = []                      # [{"id", "kind", "to", "value"}]，按入队顺序
        self.items = {}                     # 队列号 → 条目
        self.outcomes = collections.deque()
        self.default_outcome = "sent"
        self.fail_enqueue = None            # 设了异常对象，入队就抛它
        self.fail_once = None               # 设了异常对象，下一次入队抛它（只抛一次）
        self.image_calls = []               # image_config 收到的 auto 取值
        self.image_error = None             # 设了异常对象，image_config 就抛它
        self.contact_map = {}               # wxid → 有 display_name 的对象
        self.contact_error = None
        self.self_wxid = "wxid_me"
        self.events = queue.Queue()
        self._stop_events = False
        self._seq = itertools.count(1)
        self.iter_calls = []                # iter_events 被调用的参数
        self.iter_error = None              # 设了异常对象，下一次 iter_events 抛它（只抛一次）
        self.contacts = SimpleNamespace(contact_map=self._contact_map)

    # ---- 发送 ----
    def _enqueue(self, kind, to, value):
        if self.fail_enqueue is not None:
            raise self.fail_enqueue
        if self.fail_once is not None:
            err, self.fail_once = self.fail_once, None
            raise err
        iid = "s%06d" % next(self._seq)
        outcome = self.outcomes.popleft() if self.outcomes else self.default_outcome
        self.items[iid] = {"id": iid, "kind": kind, "to": to, "value": value,
                           "state": "queued" if outcome == "queued" else outcome,
                           "error": "GatewayError: 网关没连上" if outcome == "failed" else None}
        self.sent.append(self.items[iid])
        return {"id": iid, "position": 1}

    def send_text(self, to, text, *args, **kwargs):
        return self._enqueue("text", to, text)

    def send_image(self, to, path, *args, **kwargs):
        return self._enqueue("image", to, path)

    def send_file(self, to, path, *args, **kwargs):
        return self._enqueue("file", to, path)

    def queue(self):
        return SimpleNamespace(get=self.items.get)

    def finish(self, queue_id, state, error=None):
        """把一条排队中的消息改成最终结果。"""
        self.items[queue_id].update(state=state, error=error)

    def sent_pairs(self):
        return [(s["kind"], s["to"]) for s in self.sent]

    # ---- 网关配置 / 联系人 ----
    def image_config(self, auto=None):
        self.image_calls.append(auto)                                 # 每次尝试都记，失败也记
        if self.image_error is not None:
            raise self.image_error
        return {"auto": 1 if auto is None else auto}

    def _contact_map(self):
        if self.contact_error is not None:
            raise self.contact_error
        return self.contact_map

    # ---- 事件流 ----
    def push(self, msg):
        self.events.put(msg)

    def iter_events(self, follow=True, from_end=True, should_stop=None):
        self.iter_calls.append((follow, from_end))
        if self.iter_error is not None:
            err, self.iter_error = self.iter_error, None
            raise err
        while not self._stop_events and not (should_stop and should_stop()):
            try:
                yield self.events.get(timeout=0.02)
            except queue.Empty:
                continue

    def stop_events(self):
        """让 iter_events 的跟随读取结束（引擎停下之后由测试调用）。"""
        self._stop_events = True


class FakeClock:
    """可以手动拨动的时钟。"""

    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def until(cond, timeout=5.0, interval=0.01):
    """等条件成立；超时返回 False（后台线程的断言都用它，不用固定 sleep）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(interval)
    return bool(cond())


def captured(response):
    """造一个记录参数的假 HTTP 函数（AI 接口用）。签名和真实的 wxhook.automation.http.post_json 一致：
    post(url, body, headers, timeout)，请求体在前、请求头在后；calls 里是 (url, body, headers, timeout)。返回固定响应。"""
    return captured_webhook(response)


def captured_webhook(response):
    """同上（Webhook 和 AI 共用这一个）：post(url, payload, headers=…, timeout=…)，calls 里是 (url, payload, headers, timeout)。"""
    calls = []

    def post(url, payload, headers=None, timeout=10.0):
        calls.append((url, payload, headers, timeout))
        return response() if callable(response) else response
    post.calls = calls
    return post
