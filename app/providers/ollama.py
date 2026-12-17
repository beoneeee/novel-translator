"""Model chạy local qua Ollama."""
from __future__ import annotations

import os
import base64

from .base import LLMResult, Provider, ProviderError, post_json


class OllamaProvider(Provider):
    id = "ollama"
    label = "Ollama (chạy local)"
    suggested_models = ["qwen2.5:14b", "qwen2.5:32b"]

    def _host(self) -> str:
        return os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")

    def configured(self) -> bool:
        return True  # không cần key; lỗi kết nối sẽ báo khi gọi

    async def complete(self, *, system, user, model, temperature, max_tokens, task="translate", images=None):
        if not model:
            raise ProviderError("Chưa chọn model cho bộ truyện này")
        body = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
                "num_ctx": int(os.environ.get("OLLAMA_NUM_CTX", "16384")),
            },
        }
        if images:
            body['messages'][1]['images'] = [base64.b64encode(data).decode() for data,mime in images]
        data = await post_json(
            f"{self._host()}/api/chat",
            headers={"content-type": "application/json"},
            body=body,
            drop_on_400=(),
        )
        return LLMResult(
            text=(data.get("message") or {}).get("content", ""),
            input_tokens=data.get("prompt_eval_count", 0),
            output_tokens=data.get("eval_count", 0),
            truncated=data.get("done_reason") == "length",
        )
