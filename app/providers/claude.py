"""Anthropic Claude (Messages API)."""
from __future__ import annotations

import os
import base64

from .base import LLMResult, Provider, ProviderError, env_keys, key_pool, post_json


class ClaudeProvider(Provider):
    id = "claude"
    label = "Claude (Anthropic)"
    suggested_models = ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]

    def configured(self) -> bool:
        return bool(env_keys("ANTHROPIC_API_KEY"))

    async def complete(self, *, system, user, model, temperature, max_tokens, task="translate", images=None):
        if not env_keys("ANTHROPIC_API_KEY"):
            raise ProviderError("Thiếu ANTHROPIC_API_KEY hoặc ANTHROPIC_API_KEYS (đặt trong file .env)")
        if not model:
            raise ProviderError("Chưa chọn model cho bộ truyện này")
        base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            # system ổn định → bật prompt caching để rẻ hơn khi dịch nhiều chunk/chương
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
        }
        if images:
            body['messages'][0]['content'] = [{'type':'image','source':{'type':'base64','media_type':mime,'data':base64.b64encode(data).decode()}} for data,mime in images] + [{'type':'text','text':user}]
        data = await post_json(
            f"{base}/v1/messages",
            headers={"anthropic-version": "2023-06-01", "content-type": "application/json"},
            body=body,
            pool=key_pool("ANTHROPIC_API_KEY", "Claude"),
            auth=lambda k: {"x-api-key": k},
        )
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage", {})
        return LLMResult(
            text=text,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cache_read_input_tokens", 0),
            truncated=data.get("stop_reason") == "max_tokens",
        )
