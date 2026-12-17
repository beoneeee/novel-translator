"""Google Gemini (generateContent)."""
from __future__ import annotations

import os
import base64

from .base import LLMResult, Provider, ProviderError, env_keys, key_pool, post_json

_CATEGORIES = [
    "HARM_CATEGORY_HARASSMENT",
    "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT",
]


class GeminiProvider(Provider):
    id = "gemini"
    label = "Google Gemini"
    suggested_models = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-flash-latest", "gemini-3.5-flash"]

    def configured(self) -> bool:
        return bool(env_keys("GEMINI_API_KEY"))

    async def complete(self, *, system, user, model, temperature, max_tokens, task="translate", images=None):
        if not env_keys("GEMINI_API_KEY"):
            raise ProviderError("Thiếu GEMINI_API_KEY hoặc GEMINI_API_KEYS (đặt trong file .env)")
        if not model:
            raise ProviderError("Chưa chọn model cho bộ truyện này")
        base = os.environ.get(
            "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
        ).rstrip("/")
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            # truyện có thể có cảnh bạo lực/người lớn; dịch trung thực nên tắt bộ lọc cứng
            "safetySettings": [{"category": c, "threshold": "BLOCK_NONE"} for c in _CATEGORIES],
        }
        if task == 'context_review':
            from ..context_review import review_response_schema
            body['generationConfig'].update(responseMimeType='application/json',responseJsonSchema=review_response_schema(user))
        if images:
            body['contents'][0]['parts'] = [{'inlineData':{'mimeType':mime,'data':base64.b64encode(data).decode()}} for data,mime in images] + [{'text':user}]
        if task == 'manga_ocr':
            from ..manga import OCR_SCHEMA
            body['generationConfig'].update(responseMimeType='application/json',responseJsonSchema=OCR_SCHEMA)
        data = await post_json(
            f"{base}/models/{model}:generateContent",
            headers={"content-type": "application/json"},
            body=body,
            drop_on_400=(),
            pool=key_pool("GEMINI_API_KEY", "Gemini"),
            auth=lambda k: {"x-goog-api-key": k},
        )
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "không rõ")
            raise ProviderError(f"Gemini không trả kết quả (blockReason: {reason})")
        cand = cands[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
        finish = cand.get("finishReason", "")
        if not text and finish in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION"}:
            raise ProviderError(f"Gemini từ chối nội dung (finishReason: {finish})")
        usage = data.get("usageMetadata", {})
        return LLMResult(
            text=text,
            input_tokens=usage.get("promptTokenCount", 0),
            output_tokens=usage.get("candidatesTokenCount", 0),
            cached_tokens=usage.get("cachedContentTokenCount", 0),
            truncated=finish == "MAX_TOKENS",
        )
