from app.providers.base import quota_kind, retry_hint

MINUTE = ('{"error": {"code": 429, "message": "You exceeded your current quota, please check your plan and billing '
          'details. * Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, '
          'limit: 15, model: gemini-3.5-flash-lite\nPlease retry in 47.69s.", "details": [{"quotaId": '
          '"GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}, {"retryDelay": "47s"}]}}')
DAY = MINUTE.replace("PerMinute", "PerDay").replace("47.69s", "13h")


def test_gemini_per_minute_is_short():
    assert quota_kind(429, MINUTE) == "short"
    assert retry_hint(MINUTE) == 47.69


def test_gemini_per_minute_without_quota_id_uses_retry_hint():
    text = MINUTE.split('"details"')[0]
    assert quota_kind(429, text) == "short"


def test_gemini_per_day_is_long():
    assert quota_kind(429, DAY) == "long"


def test_openai_insufficient_quota_still_long():
    assert quota_kind(429, '{"error": {"code": "insufficient_quota"}}') == "long"


def test_env_keys_numbered_one_per_line(monkeypatch):
    from app.providers.base import env_keys
    for var in ("TESTPROV_API_KEY", "TESTPROV_API_KEYS", "TESTPROV_API_KEY_1", "TESTPROV_API_KEY_2", "TESTPROV_API_KEY_10"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("TESTPROV_API_KEY_10", "k10")
    monkeypatch.setenv("TESTPROV_API_KEY_2", ' "k2" ')
    monkeypatch.setenv("TESTPROV_API_KEY_1", "k1")
    monkeypatch.setenv("TESTPROV_API_KEYS", "old1,k2")
    monkeypatch.setenv("TESTPROV_API_KEY", "single")
    monkeypatch.setenv("TESTPROV_API_KEY_X", "ignored")
    # đánh số theo thứ tự số (1, 2, 10), rồi tới kiểu cũ; trùng thì bỏ
    assert env_keys("TESTPROV_API_KEY") == ["k1", "k2", "k10", "old1", "single"]
