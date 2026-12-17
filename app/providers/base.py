"""Giao diện chung cho mọi nhà cung cấp mô hình + hàm gọi HTTP có retry và xoay vòng API key."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Optional

import httpx

log = logging.getLogger("novel_translator.providers")


class ProviderError(Exception):
    """Lỗi gọi mô hình (thiếu key, hết hạn mức, bị chặn nội dung...)."""


class QuotaExhausted(ProviderError):
    """Mọi key của nhà cung cấp đều hết hạn mức / hết tiền, hoặc gọi mãi không được: nên chuyển model dự phòng."""


@dataclass
class LLMResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    truncated: bool = False   # output bị cắt do chạm max_tokens


class Provider(ABC):
    id: str = ""
    label: str = ""
    suggested_models: list[str] = []

    @abstractmethod
    def configured(self) -> bool:
        """Đã có API key / địa chỉ server chưa."""

    @abstractmethod
    async def complete(
        self,
        *,
        system: str,
        user: str,
        model: str,
        temperature: float,
        max_tokens: int,
        task: str = "translate",
        images: list[tuple[bytes, str]] | None = None,
    ) -> LLMResult: ...


# ---------- thông báo cho người dùng (đổi key, chuyển model dự phòng) ----------
# Tác vụ dịch đọc các thông báo phát sinh từ lúc nó bắt đầu để hiện trên thanh tiến độ.
EVENTS: deque[tuple[float, str]] = deque(maxlen=50)


def note(msg: str) -> None:
    EVENTS.append((time.time(), msg))
    log.warning(msg)


def notes_since(t: float, limit: int = 5) -> list[str]:
    out: list[str] = []
    for at, msg in EVENTS:
        if at >= t and msg not in out:
            out.append(msg)
    return out[-limit:]


_WAIT_CONTEXT=ContextVar('provider_wait_context',default=None)


@contextmanager
def provider_progress(callback,should_stop=None):
    token=_WAIT_CONTEXT.set((callback,should_stop))
    try:yield
    finally:_WAIT_CONTEXT.reset(token)


async def rate_wait(seconds,label):
    import math
    seconds=max(0,seconds);context=_WAIT_CONTEXT.get();identifier=object()
    note(f'Đang chờ giới hạn tốc độ {label} (còn ~{math.ceil(seconds)}s)…')
    if not context:
        await asyncio.sleep(seconds);return
    callback,should_stop=context;callback(identifier,seconds,label)
    try:
        remaining=seconds
        while remaining>0:
            if should_stop and should_stop():
                from ..translator import Cancelled
                raise Cancelled()
            step=min(.5,remaining);await asyncio.sleep(step);remaining-=step
    finally:callback(identifier,0,label)


# ---------- xoay vòng API key ----------
LONG_BENCH = 3 * 3600     # key hết hạn mức ngày / hết tiền: tạm bỏ 3 giờ rồi thử lại
SHORT_BENCH = 60          # key chạm giới hạn theo phút: nghỉ 1 phút


def env_keys(name: str) -> list[str]:
    """Đọc key từ NAME (một key), NAMES (nhiều key, cách nhau bằng dấu phẩy / chấm phẩy / xuống dòng)
    và NAME_1, NAME_2, ... (mỗi key một dòng, theo thứ tự số)."""
    numbered = sorted((int(m.group(1)), value) for var, value in os.environ.items()
                      if (m := re.fullmatch(re.escape(name) + r"_(\d+)", var)))
    keys: list[str] = []
    for raw in (*(value for _, value in numbered), os.environ.get(name + "S", ""), os.environ.get(name, "")):
        for k in re.split(r"[,;\s]+", raw):
            k = k.strip().strip('"').strip("'")
            if k and k not in keys:
                keys.append(k)
    return keys


class KeyPool:
    """Danh sách key của một nhà cung cấp. Key đang dùng hết hạn mức thì chuyển sang key kế tiếp."""

    def __init__(self, env: str, label: str):
        self.env = env
        self.label = label
        self.cursor = 0
        self.until: dict[str, float] = {}     # key -> thời điểm được dùng lại
        self.long: set[str] = set()           # key đang bị tạm bỏ vì hết hạn mức ngày / hết tiền

    def keys(self) -> list[str]:
        return env_keys(self.env)

    def name(self, key: str) -> str:
        ks = self.keys()
        return f"key {ks.index(key) + 1}/{len(ks)}" if key in ks else "key"

    def current(self) -> Optional[str]:
        ks, now = self.keys(), time.monotonic()
        for i in range(len(ks)):
            k = ks[(self.cursor + i) % len(ks)]
            if self.until.get(k, 0) <= now:
                self.long.discard(k)
                self.cursor = (self.cursor + i) % len(ks)
                return k
        return None

    def bench(self, key: str, seconds: float, long: bool) -> None:
        self.until[key] = time.monotonic() + seconds
        (self.long.add if long else self.long.discard)(key)
        ks = self.keys()
        if key in ks:
            self.cursor = (ks.index(key) + 1) % len(ks)

    def all_long(self) -> bool:
        ks = self.keys()
        return bool(ks) and all(k in self.long and self.until.get(k, 0) > time.monotonic() for k in ks)

    def wait(self) -> float:
        now = time.monotonic()
        return max(0.0, min((self.until.get(k, 0) - now for k in self.keys()), default=0.0))


_POOLS: dict[str, KeyPool] = {}


def key_pool(env: str, label: str) -> KeyPool:
    if env not in _POOLS:
        _POOLS[env] = KeyPool(env, label)
    return _POOLS[env]


# Lỗi "hết hạn mức dài hạn" (hết lượt trong ngày, hết tiền, hết credit) khác với "gọi quá nhanh trong phút"
_LONG_RE = re.compile(
    r"per ?day|perday|daily|insufficient_quota|credit balance|billing|payment|exceeded your current quota|"
    r"quota exceeded for metric[^\"]*day|out of credits|insufficient (credits|balance)",
    re.I,
)


_MINUTE_RE = re.compile(r"per ?minute|perminute|per_minute|rpm|tpm", re.I)
_DAY_RE = re.compile(r"per ?day|perday|per_day|daily|rpd", re.I)
_RETRY_IN_RE = re.compile(r"retry in ([\d.]+)\s*s|\"retryDelay\"\s*:\s*\"([\d.]+)s\"", re.I)


def retry_hint(text: str) -> Optional[float]:
    """Số giây mà API bảo chờ (Gemini: "Please retry in 47.6s" / "retryDelay": "47s")."""
    m = _RETRY_IN_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(1) or m.group(2))
    except ValueError:
        return None


def quota_kind(status: int, text: str) -> Optional[str]:
    """'long' = hết hạn mức ngày / hết tiền, 'short' = giới hạn tốc độ; None = không phải lỗi hạn mức."""
    if status == 429:
        # Gemini luôn ghi "You exceeded your current quota ... billing" kể cả khi chỉ chạm giới hạn theo phút:
        # phải xem quotaId / thời gian chờ trước khi kết luận là hết hạn mức ngày.
        if _DAY_RE.search(text):
            return "long"
        if _MINUTE_RE.search(text):
            return "short"
        hint = retry_hint(text)
        if hint is not None and hint <= 120:
            return "short"
    if status == 402:
        return "long"
    if status in (400, 403) and re.search(r"credit balance|billing|insufficient_quota|quota", text, re.I):
        return "long"
    if status == 429:
        return "long" if _LONG_RE.search(text) else "short"
    return None


RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


async def post_json(
    url: str,
    *,
    headers: dict,
    body: dict,
    drop_on_400: tuple[str, ...] = ("temperature",),
    attempts: int = 4,
    timeout: float = 600.0,
    pool: Optional[KeyPool] = None,
    auth: Optional[Callable[[str], dict]] = None,
) -> dict:
    """POST JSON, retry khi quá tải/hết nhịp, tự bỏ tham số mà model từ chối (vd. temperature).

    Có `pool` + `auth`: mỗi lượt lấy key đang dùng được; key hết hạn mức thì chuyển ngay sang key kế tiếp
    (không chờ). Mọi key hết hạn mức ngày / hết tiền thì ném QuotaExhausted để chuyển model dự phòng."""
    body = dict(body)
    last = ""
    tries = 0                                     # lượt thử lỗi tạm thời (mạng, 5xx, 429 khi chỉ có 1 key)
    rotations = 0                                 # lượt đổi key, giới hạn riêng để không lặp vô hạn
    max_rot = 3 * max(1, len(pool.keys())) if pool else 0
    async with httpx.AsyncClient(timeout=timeout) as client:
        while tries < attempts:
            key = None
            h = headers
            if pool is not None and pool.keys():
                key = pool.current()
                if key is None:
                    if pool.all_long():
                        raise QuotaExhausted(f"Cả {len(pool.keys())} key {pool.label} đều hết hạn mức. Lỗi cuối: {last}")
                    await rate_wait(min(pool.wait() + 0.5, 60),pool.label)
                    tries += 1
                    continue
                h = {**headers, **(auth(key) if auth else {})}
            try:
                r = await client.post(url, headers=h, json=body)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = f"{type(e).__name__}: {e}"
                await asyncio.sleep(min(2 ** tries * 2, 30))
                tries += 1
                continue

            if r.status_code < 300:
                return r.json()

            full = r.text[:5000]
            text = full[:600]
            last = f"HTTP {r.status_code}: {text}"
            kind = quota_kind(r.status_code, full)
            hint = retry_hint(full)
            bad_key = r.status_code in (401, 403) and kind is None and key is not None and len(pool.keys()) > 1
            if bad_key:
                kind = "long"   # một key sai / bị khóa trong danh sách: bỏ qua nó, dùng key khác

            # giới hạn tốc độ mà chỉ có 1 key: chờ rồi thử lại như thường (nhánh RETRY_STATUS bên dưới)
            if kind == "short" and (key is None or len(pool.keys()) < 2):
                kind = None
            if kind and key is not None and rotations < max_rot:
                ra = r.headers.get("retry-after")
                if kind == "long":
                    pool.bench(key, LONG_BENCH, long=True)
                    reason = "bị từ chối (key sai hoặc bị khóa?)" if bad_key else "hết hạn mức"
                else:
                    secs = int(ra) if ra and ra.isdigit() else (hint + 1 if hint else SHORT_BENCH)
                    pool.bench(key, min(secs, 300), long=False)
                    reason = "chạm giới hạn tốc độ"
                rotations += 1
                nxt = pool.current()
                if nxt and nxt != key:
                    note(f"{pool.label} {pool.name(key)} {reason}, chuyển sang {pool.name(nxt)}")
                continue
            if kind == "long":
                raise QuotaExhausted(f"{pool.label if pool else 'API'} hết hạn mức. {last}")

            if r.status_code == 400:
                dropped = False
                for k in drop_on_400:
                    if k in body and k in text.lower():
                        body.pop(k)
                        dropped = True
                if dropped:
                    continue
                raise ProviderError(last)

            if r.status_code in RETRY_STATUS:
                wait = 2 ** tries * 2
                ra = r.headers.get("retry-after")
                if ra and ra.isdigit():
                    wait = min(int(ra), 60)
                elif hint:
                    wait = hint + 1
                if r.status_code==429:await rate_wait(min(wait,60),pool.label if pool else 'API')
                else:await asyncio.sleep(min(wait,60))
                tries += 1
                continue

            raise ProviderError(last)
    # gọi mãi không được (quá tải kéo dài, mất mạng): cũng nên thử model dự phòng
    raise QuotaExhausted(f"Gọi API thất bại sau {attempts} lần. Lỗi cuối: {last}")
