"""Kiểm tra dạng request/response của từng provider bằng transport giả (không gọi mạng thật)."""
import asyncio
import json

import httpx
import pytest

from app.providers import base, get_provider
from app.providers.base import ProviderError


REAL_CLIENT = httpx.AsyncClient  # giữ bản gốc để install() gọi nhiều lần không bị bọc chồng


def install(monkeypatch, handler):
    base._POOLS.clear()   # trạng thái xoay vòng key không lan sang test khác
    real = REAL_CLIENT
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(base.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(wrapped), **kw))

    async def no_sleep(_):
        return None

    monkeypatch.setattr(base.asyncio, "sleep", no_sleep)
    return seen


def run(coro):
    return asyncio.run(coro)


KW = dict(system="SYS", user="USER", model="m", temperature=0.4, max_tokens=1000)


def test_claude_request_and_parse(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    seen = install(monkeypatch, lambda r: httpx.Response(200, json={
        "content": [{"type": "text", "text": "[1] xin chào"}],
        "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 7},
        "stop_reason": "max_tokens",
    }))
    res = run(get_provider("claude").complete(**KW))
    req = seen[0]
    body = json.loads(req.content)
    assert req.url.path == "/v1/messages" and req.headers["x-api-key"] == "k"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}   # prompt caching
    assert body["messages"] == [{"role": "user", "content": "USER"}]
    assert res.text == "[1] xin chào" and res.cached_tokens == 7 and res.truncated


def test_openai_drops_rejected_temperature(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    calls = []

    def handler(r):
        body = json.loads(r.content)
        calls.append(body)
        if "temperature" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported value: 'temperature' does not support 0.4"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {}})

    install(monkeypatch, handler)
    res = run(get_provider("openai").complete(**KW))
    assert res.text == "ok" and len(calls) == 2
    assert "max_completion_tokens" in calls[0] and "temperature" not in calls[1]


def test_gemini_request_shape_and_block(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    seen = install(monkeypatch, lambda r: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": "a"}, {"text": "b"}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2},
    }))
    res = run(get_provider("gemini").complete(**KW))
    body = json.loads(seen[0].content)
    assert seen[0].url.path.endswith("/models/m:generateContent")
    assert body["systemInstruction"]["parts"][0]["text"] == "SYS"
    assert all(s["threshold"] == "BLOCK_NONE" for s in body["safetySettings"])
    assert res.text == "ab"
    assert 'responseJsonSchema' not in body['generationConfig']

    install(monkeypatch, lambda r: httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]}))
    with pytest.raises(ProviderError, match="từ chối"):
        run(get_provider("gemini").complete(**KW))


def test_gemini_context_review_requests_json_and_restricts_absolute_paragraph_ids(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEY','k')
    seen=install(monkeypatch,lambda r:httpx.Response(200,json={
        'candidates':[{'content':{'parts':[{'text':'[]'}]},'finishReason':'STOP'}]}))
    run(get_provider('gemini').complete(**{**KW,'user':json.dumps({'items':[{'paragraph':117},{'paragraph':243}]}),'task':'context_review'}))
    config=json.loads(seen[0].content)['generationConfig']
    assert config['responseMimeType']=='application/json'
    schema=config['responseJsonSchema']
    assert schema['type']=='array' and schema['items']['properties']['paragraph']['enum']==[117,243]
    assert 'verdict' in schema['items']['required'] and 'edits' in schema['items']['required']


def test_retry_on_429_then_success(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    n = {"i": 0}

    def handler(r):
        n["i"] += 1
        if n["i"] < 3:
            return httpx.Response(429, headers={"retry-after": "1"}, json={"error": "slow down"})
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "usage": {}})

    install(monkeypatch, handler)
    assert run(get_provider("claude").complete(**KW)).text == "ok" and n["i"] == 3


def test_auth_error_not_retried_and_clear(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "bad")
    n = {"i": 0}

    def handler(r):
        n["i"] += 1
        return httpx.Response(401, json={"error": {"message": "invalid x-api-key"}})

    install(monkeypatch, handler)
    with pytest.raises(ProviderError, match="401"):
        run(get_provider("claude").complete(**KW))
    assert n["i"] == 1


def test_ollama_shape(monkeypatch):
    seen = install(monkeypatch, lambda r: httpx.Response(200, json={"message": {"content": "x"}, "done_reason": "stop"}))
    assert run(get_provider("ollama").complete(**KW)).text == "x"
    assert json.loads(seen[0].content)["stream"] is False


# ---------- xoay vòng key & model dự phòng ----------
GEM_OK = {"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}], "usageMetadata": {}}
GEM_DAY = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                     "message": "Quota exceeded for metric: generate_content_free_tier_requests, quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier"}}


def test_rotates_to_next_key_when_daily_quota_hit(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEYS", "k1, k2,k3")
    used = []

    def handler(r):
        k = r.headers["x-goog-api-key"]
        used.append(k)
        return httpx.Response(429, json=GEM_DAY) if k in ("k1", "k2") else httpx.Response(200, json=GEM_OK)

    install(monkeypatch, handler)
    assert run(get_provider("gemini").complete(**KW)).text == "ok"
    assert used == ["k1", "k2", "k3"]
    # lần gọi sau đi thẳng vào key còn hạn mức, không thử lại key đã hết
    used.clear()
    run(get_provider("gemini").complete(**KW))
    assert used == ["k3"]
    assert any("key 2/3" in m for _, m in base.EVENTS)


def test_all_keys_exhausted_raises_quota(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEYS", "a,b")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    install(monkeypatch, lambda r: httpx.Response(429, json=GEM_DAY))
    with pytest.raises(base.QuotaExhausted, match="Cả 2 key"):
        run(get_provider("gemini").complete(**KW))


def test_bad_key_in_list_is_skipped(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEYS", "bad,good")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def handler(r):
        if r.headers["x-api-key"] == "bad":
            return httpx.Response(401, json={"error": {"message": "invalid x-api-key"}})
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "usage": {}})

    install(monkeypatch, handler)
    assert run(get_provider("claude").complete(**KW)).text == "ok"


def test_fallback_model_used_when_main_exhausted(monkeypatch):
    from app.models import SeriesConfig
    from app.providers import complete_for

    monkeypatch.setenv("GEMINI_API_KEYS", "a")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "c")

    def handler(r):
        if "googleapis" in str(r.url):
            return httpx.Response(429, json=GEM_DAY)
        body = json.loads(r.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "dự phòng:" + body["model"]}], "usage": {}})

    install(monkeypatch, handler)
    kw = {k: v for k, v in KW.items() if k != "model"}
    cfg = SeriesConfig(title="t", provider="gemini", model="g", fallback_provider="claude", fallback_model="claude-haiku-5-5")
    assert run(complete_for(cfg, **kw)).text == "dự phòng:claude-haiku-5-5"
    # không đặt dự phòng: báo lỗi rõ ràng, gợi ý cách xử lý
    cfg2 = SeriesConfig(title="t", provider="gemini", model="g")
    with pytest.raises(ProviderError, match="model dự phòng"):
        run(complete_for(cfg2, **kw))
