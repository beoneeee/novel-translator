"""OpenAI và mọi dịch vụ tương thích OpenAI (OpenRouter, DeepSeek, LM Studio, vLLM...)."""
from __future__ import annotations

import os
import base64

from .base import LLMResult, Provider, ProviderError, env_keys, key_pool, post_json


class OpenAIProvider(Provider):
    def __init__(
        self,
        *,
        id: str,
        label: str,
        key_env: str,
        base_env: str,
        default_base: str | None,
        token_param: str,
        suggested_models: list[str],
        key_required: bool = True,
    ):
        self.id = id
        self.label = label
        self.suggested_models = suggested_models
        self._key_env = key_env
        self._base_env = base_env
        self._default_base = default_base
        self._token_param = token_param
        self._key_required = key_required

    def _base(self) -> str | None:
        return (os.environ.get(self._base_env) or self._default_base or "").rstrip("/") or None

    def configured(self) -> bool:
        if not self._base():
            return False
        return bool(env_keys(self._key_env)) if self._key_required else True

    async def complete(self, *, system, user, model, temperature, max_tokens, task="translate", images=None):
        base = self._base()
        if not base:
            raise ProviderError(f"Thiếu {self._base_env} (địa chỉ API) trong file .env")
        has_key = bool(env_keys(self._key_env))
        if self._key_required and not has_key:
            raise ProviderError(f"Thiếu {self._key_env} hoặc {self._key_env}S trong file .env")
        if not model:
            raise ProviderError("Chưa chọn model cho bộ truyện này")
        headers = {"content-type": "application/json"}
        body = {
            "model": model,
            "temperature": temperature,
            self._token_param: max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        # nhiều model mới từ chối temperature hoặc tên tham số token → thử bỏ/đổi
        if images:
            body['messages'][1]['content'] = [{'type':'image_url','image_url':{'url':'data:'+mime+';base64,'+base64.b64encode(data).decode()}} for data,mime in images] + [{'type':'text','text':user}]
        data = await post_json(
            f"{base}/chat/completions", headers=headers, body=body, drop_on_400=("temperature",),
            pool=key_pool(self._key_env, self.label.split(" (")[0]) if has_key else None,
            auth=lambda k: {"authorization": f"Bearer {k}"},
        )
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        usage = data.get("usage", {})
        details = usage.get("prompt_tokens_details") or {}
        return LLMResult(
            text=text,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            cached_tokens=details.get("cached_tokens", 0),
            truncated=choice.get("finish_reason") == "length",
        )
