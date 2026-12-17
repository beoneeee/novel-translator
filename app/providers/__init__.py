"""Danh sách provider. Thêm provider mới: viết class kế thừa Provider rồi đăng ký ở đây."""
from __future__ import annotations

from .base import LLMResult, Provider, ProviderError, QuotaExhausted, note, notes_since
from .claude import ClaudeProvider
from .gemini import GeminiProvider
from .mock import MockProvider
from .ollama import OllamaProvider
from .openai_compat import OpenAIProvider

_PROVIDERS: dict[str, Provider] = {}


def _register(p: Provider) -> None:
    _PROVIDERS[p.id] = p


_register(ClaudeProvider())
_register(
    OpenAIProvider(
        id="openai",
        label="OpenAI",
        key_env="OPENAI_API_KEY",
        base_env="OPENAI_BASE_URL",
        default_base="https://api.openai.com/v1",
        token_param="max_completion_tokens",
        suggested_models=["gpt-4o", "gpt-4o-mini"],
    )
)
_register(
    OpenAIProvider(
        id="openai_compat",
        label="OpenAI-compatible (OpenRouter, DeepSeek, LM Studio...)",
        key_env="COMPAT_API_KEY",
        base_env="COMPAT_BASE_URL",
        default_base=None,
        token_param="max_tokens",
        suggested_models=[],
        key_required=False,
    )
)
_register(GeminiProvider())
_register(OllamaProvider())
_register(MockProvider())


def get_provider(pid: str) -> Provider:
    try:
        return _PROVIDERS[pid]
    except KeyError:
        raise ProviderError(f"Provider không tồn tại: {pid!r}")


async def complete_for(cfg, **kw) -> LLMResult:
    """Gọi model chính của bộ truyện; mọi key hết hạn mức (hoặc gọi mãi không được) thì chuyển model dự phòng."""
    from ..usage_metrics import measured
    try:
        return await measured(get_provider(cfg.provider),cfg.model,kw)
    except TypeError as error:
        if kw.get('images') and 'images' in str(error):
            raise ProviderError('Provider này không đọc được ảnh; hãy chọn model Gemini, Claude hoặc model có vision.') from error
        raise
    except QuotaExhausted as e:
        fp, fm = (cfg.fallback_provider or "").strip(), (cfg.fallback_model or "").strip()
        if not fp or (fp == cfg.provider and fm == cfg.model):
            raise ProviderError(f"{e} Đặt thêm key (…_API_KEYS) hoặc model dự phòng trong Cài đặt để dịch tiếp.") from e
        p = get_provider(fp)
        if not p.configured():
            raise ProviderError(f"{e} Model dự phòng {p.label} chưa có API key trong .env.") from e
        note(f"{get_provider(cfg.provider).label} hết hạn mức, đang dùng model dự phòng {p.label} / {fm or '(mặc định)'}")
        return await measured(p,fm,kw)


def list_providers() -> list[dict]:
    return [
        {
            "id": p.id,
            "label": p.label,
            "configured": p.configured(),
            "suggested_models": p.suggested_models,
        }
        for p in _PROVIDERS.values()
    ]


__all__ = ["LLMResult", "Provider", "ProviderError", "QuotaExhausted", "complete_for", "get_provider", "list_providers", "notes_since"]
