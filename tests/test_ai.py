# -*- coding: utf-8 -*-
"""tests/test_ai.py — 三种接口协议的请求体与响应解析；出错时不抛到调用方之外；接口限流（429）的重试。HTTP 全部用假函数。"""
import os
import sys
import threading
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes import FakeClock, captured  # noqa: E402
from wxhook.automation import ai  # noqa: E402
from wxhook.automation.http import HttpError  # noqa: E402

CFG = {"format": "openai", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "api_key": "sk-test",
       "prompt": "你是助手"}
MSGS = [{"role": "system", "content": "你是助手"},
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好，有什么可以帮你？"},
        {"role": "user", "content": "问一下价格"}]
LIMITED = (429, {"error": {"message": "该模型当前访问量过大"}})


def test_openai_request_and_response():
    url, headers, body = ai.build_request(CFG, MSGS)
    assert url == "https://api.openai.com/v1/chat/completions"
    assert headers == {"Authorization": "Bearer sk-test"}
    assert body["model"] == "gpt-4o-mini" and body["messages"] == MSGS and body["max_tokens"] == ai.MAX_TOKENS
    assert ai.parse_response("openai", 200, {"choices": [{"message": {"content": "  价格是 100 元。"}}]}) == "价格是 100 元。"
    assert ai.parse_response("openai", 200, {"choices": [{"message": {"content": [{"type": "text", "text": "分段"},
                                                                                {"type": "text", "text": "内容"}]}}]}) == "分段内容"
    assert ai.parse_response("openai", 200, {"choices": []}) == ""            # 没内容：不回复


def test_anthropic_request_and_response():
    cfg = dict(CFG, format="anthropic", base_url="https://api.anthropic.com", model="claude-sonnet-4-5")
    url, headers, body = ai.build_request(cfg, MSGS)
    assert url == "https://api.anthropic.com/v1/messages"                     # 缺版本段自动补 /v1
    assert headers == {"x-api-key": "sk-test", "anthropic-version": "2023-06-01"}
    assert body["system"] == "你是助手" and body["model"] == "claude-sonnet-4-5"
    assert body["messages"] == [{"role": "user", "content": "你好"},
                                {"role": "assistant", "content": "你好，有什么可以帮你？"},
                                {"role": "user", "content": "问一下价格"}]
    assert ai.build_request(dict(cfg, base_url="https://api.anthropic.com/v1/"), MSGS)[0] == url   # 已带 /v1 不重复补
    resp = {"content": [{"type": "text", "text": "价格是 "}, {"type": "text", "text": "100 元。"}]}
    assert ai.parse_response("anthropic", 200, resp) == "价格是 100 元。"


def test_anthropic_merges_same_role_and_drops_leading_assistant():
    cfg = dict(CFG, format="anthropic")
    msgs = [{"role": "user", "content": "早上好"}, {"role": "user", "content": "在吗"},
            {"role": "assistant", "content": "在的"}, {"role": "assistant", "content": "请说"}]
    body = ai.build_request(cfg, msgs)[2]
    assert body["messages"] == [{"role": "user", "content": "早上好\n在吗"}, {"role": "assistant", "content": "在的\n请说"}]
    body = ai.build_request(cfg, [{"role": "assistant", "content": "本机先说的话"}] + msgs)[2]
    assert body["messages"][0] == {"role": "user", "content": "早上好\n在吗"}     # 开头的 assistant 去掉


def test_gemini_request_and_response():
    cfg = dict(CFG, format="gemini", base_url="https://generativelanguage.googleapis.com", model="gemini-2.5-flash")
    url, headers, body = ai.build_request(cfg, MSGS)
    assert url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    assert headers == {"x-goog-api-key": "sk-test"}                           # Key 放请求头，不进地址
    assert body["systemInstruction"] == {"parts": [{"text": "你是助手"}]}
    assert body["contents"] == [{"role": "user", "parts": [{"text": "你好"}]},
                                {"role": "model", "parts": [{"text": "你好，有什么可以帮你？"}]},
                                {"role": "user", "parts": [{"text": "问一下价格"}]}]
    assert ai.build_request(dict(cfg, base_url="https://gw.example.com/v1beta"), MSGS)[0] == "https://gw.example.com/v1beta/models/gemini-2.5-flash:generateContent"
    resp = {"candidates": [{"content": {"parts": [{"text": "价格是 "}, {"text": "100 元。"}]}}]}
    assert ai.parse_response("gemini", 200, resp) == "价格是 100 元。"


@pytest.mark.parametrize("patch", [
    {"api_key": ""}, {"model": ""}, {"base_url": " "}, {"format": "grpc"},
])
def test_incomplete_config_is_a_clear_error(patch):
    with pytest.raises(ai.AIError):
        ai.build_request({**CFG, **patch}, MSGS)


def test_errors_are_reported_not_raised_past_client():
    with pytest.raises(ai.AIError, match="HTTP 401"):
        ai.parse_response("openai", 401, {"error": {"message": "Incorrect API key"}})
    with pytest.raises(ai.AIError, match="HTTP 500"):
        ai.parse_response("anthropic", 500, "internal error")              # 非 JSON 响应体
    with pytest.raises(ai.AIError, match="HTTP 429"):
        ai.parse_response("gemini", 429, {"error": "quota exceeded"})
    assert ai.parse_response("openai", 200, "not json") == ""
    assert ai.parse_response("openai", 200, b'{"choices": null}') == ""     # 响应体是字节、字段缺失都不崩


def test_client_sends_config_and_surfaces_transport_errors():
    post = captured((200, {"choices": [{"message": {"content": "你好！"}}]}))
    assert ai.AIClient(CFG, post=post).reply(MSGS) == "你好！"
    assert post.calls[0][0].endswith("/chat/completions") and post.calls[0][2] == {"Authorization": "Bearer sk-test"}
    assert post.calls[0][1]["model"] == CFG["model"]                # 参数顺序同 post_json：(url, body, headers, timeout)

    def boom(url, body, headers, timeout):
        raise HttpError("请求失败：ConnectTimeout: timed out")
    with pytest.raises(ai.AIError, match="ConnectTimeout"):
        ai.AIClient(CFG, post=boom).reply(MSGS)


def test_test_question_uses_saved_prompt():
    post = captured((200, {"candidates": [{"content": {"parts": [{"text": "收到"}]}}]}))
    cfg = dict(CFG, format="gemini", prompt="")
    assert ai.AIClient(cfg, post=post).test() == "收到"
    body = post.calls[0][1]
    assert body["systemInstruction"]["parts"][0]["text"] == ai.DEFAULT_PROMPT   # 提示词为空用默认
    assert body["contents"][0]["parts"][0]["text"] == ai.TEST_QUESTION


def test_reply_length_is_capped():
    long = "很" * 5000
    assert len(ai.parse_response("openai", 200, {"choices": [{"message": {"content": long}}]})) == ai.MAX_REPLY_CHARS


# ---- 接口限流（429）自动重试 ----

def _rig(responses):
    """假时钟 + 按顺序返回 responses 的假发送函数；sleep 不真等，直接把时钟拨过去。"""
    clock = FakeClock()
    sleeps = []
    pending = iter(responses)
    post = captured(lambda: next(pending))

    def sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds)
    return SimpleNamespace(clock=clock, sleeps=sleeps, post=post, sleep=sleep)


def _client(rig, **options):
    return ai.AIClient(CFG, post=rig.post, clock=rig.clock, sleep=rig.sleep, **options)


def test_rate_limit_is_retried_every_three_seconds():
    assert (ai.RETRY_STATUS, ai.RETRY_INTERVAL, ai.RETRY_BUDGET) == (429, 3.0, 120.0)
    rig = _rig([LIMITED, LIMITED, (200, {"choices": [{"message": {"content": "到了"}}]})])
    client = _client(rig)
    assert client.reply(MSGS) == "到了"
    assert rig.sleeps == [3.0, 3.0] and client.retries == 2 and len(rig.post.calls) == 3
    assert rig.clock.now - FakeClock().now == 6.0                       # 一共只过了两次间隔的时间


def test_rate_limit_gives_up_when_the_budget_runs_out():
    rig = _rig([LIMITED] * 200)
    client = _client(rig)
    with pytest.raises(ai.AIError, match=r"已重试 39 次（共 117 秒）：接口限流（HTTP 429）：该模型当前访问量过大"):
        client.reply(MSGS)
    assert len(rig.post.calls) == 40 and client.retries == 39          # 0、3、…、117 秒各请求一次
    assert rig.clock.now - FakeClock().now <= ai.RETRY_BUDGET          # 从第一次请求算起不超过 120 秒
    timeouts = [call[3] for call in rig.post.calls]
    assert max(timeouts) == 60.0 and timeouts[-1] == 3.0               # 每次请求的超时：不超过单次上限，也不超过剩余时间


def test_slow_requests_leave_less_time_for_retries():
    """第一次请求就耗了 100 秒才回 429：只剩 20 秒可重试，之后每次请求的超时也压到剩余时间以内。"""
    rig = _rig([LIMITED] * 50)
    post = rig.post

    def slow(url, body, headers, timeout):
        status, data = post(url, body, headers, timeout)
        if len(post.calls) == 1:
            rig.clock.advance(100)
        return status, data
    client = ai.AIClient(CFG, post=slow, clock=rig.clock, sleep=rig.sleep)
    with pytest.raises(ai.AIError, match="限流"):
        client.reply(MSGS)
    assert [call[3] for call in post.calls] == [60.0, 17.0, 14.0, 11.0, 8.0, 5.0, 2.0]   # 100 秒那次 + 103…118 秒的 6 次


def test_no_retry_when_too_little_time_is_left():
    """扣掉 3 秒等待后剩余不足 1 秒：不再发注定超时的请求，直接按限流失败处理。"""
    rig = _rig([LIMITED] * 50)
    post = rig.post

    def slow(url, body, headers, timeout):
        status, data = post(url, body, headers, timeout)
        if len(post.calls) == 1:
            rig.clock.advance(101.5)
        return status, data
    client = ai.AIClient(CFG, post=slow, clock=rig.clock, sleep=rig.sleep)
    with pytest.raises(ai.AIError, match="已重试 5 次.*HTTP 429"):
        client.reply(MSGS)
    assert len(post.calls) == 6                                    # 0 秒那次 + 104.5、107.5、110.5、113.5、116.5 秒
    assert post.calls[-1][3] == 3.5 and min(call[3] for call in post.calls) >= ai.RETRY_MIN_WINDOW


def test_other_errors_are_not_retried():
    rig = _rig([(401, {"error": {"message": "Incorrect API key"}}), (200, {"choices": [{"message": {"content": "不该到这"}}]})])
    with pytest.raises(ai.AIError, match="401.*Incorrect API key") as caught:
        _client(rig).reply(MSGS)
    assert "重试" not in str(caught.value) and rig.sleeps == [] and len(rig.post.calls) == 1


def test_transport_error_after_retries_mentions_the_retries():
    calls = []

    def flaky(url, body, headers, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            return LIMITED
        raise HttpError("请求失败：ReadTimeout: timed out")
    rig = _rig([])
    client = ai.AIClient(CFG, post=flaky, clock=rig.clock, sleep=rig.sleep)
    with pytest.raises(ai.AIError, match="已重试 1 次（共 3 秒）：请求失败：ReadTimeout"):
        client.reply(MSGS)


def test_stop_request_ends_the_retrying_without_another_request():
    rig = _rig([LIMITED] * 5)
    client = _client(rig, should_stop=lambda: client.retries >= 2)     # 已经重试过两次时要求停止
    with pytest.raises(ai.AIError, match="已重试 2 次"):
        client.reply(MSGS)
    assert len(rig.post.calls) == 2 and rig.sleeps == [3.0, 3.0]        # 第二次等待之后就没有再发请求

    rig = _rig([LIMITED, (200, {"choices": [{"message": {"content": "不该到这"}}]})])
    stopping = threading.Event()

    def sleep_then_stop(seconds):
        rig.sleep(seconds)
        stopping.set()                                                # 等待的这 3 秒里服务被要求停止
    client = ai.AIClient(CFG, post=rig.post, clock=rig.clock, sleep=sleep_then_stop, should_stop=stopping.is_set)
    with pytest.raises(ai.AIError, match="已重试 1 次.*已停止重试"):
        client.reply(MSGS)
    assert len(rig.post.calls) == 1                                   # 停止之后没有再发请求


def test_test_connection_retries_the_same_way():
    rig = _rig([LIMITED, (200, {"choices": [{"message": {"content": "收到"}}]})])
    assert _client(rig).test() == "收到" and rig.sleeps == [3.0]
