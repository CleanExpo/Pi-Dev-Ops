"""The Gemini price list is dated. Tests run on a fixed day; live code still stops when prices expire."""
from __future__ import annotations

import datetime as dt

from jev_scale_support import FakeGemini, ftext

from jev_platform import gemini

LAST_DAY = max(dt.date.fromisoformat(row["valid_until"]) for row in gemini.PRICES.values())
BODY = gemini.request_body([{"role": "user", "parts": [{"text": "hello"}]}])


def _send(monkeypatch=None, on=None):
    if on:
        monkeypatch.setattr(gemini, "today", lambda: on)
    fake = FakeGemini([ftext("hi")])
    out = gemini.call(BODY, "gk-test-not-a-real-key", gemini.GeminiBudget(0.10, dict(gemini.PRICES[gemini.MODEL])), fake,
                      sleep=lambda s: None)
    return out, fake.calls


def test_the_suite_judges_prices_on_a_day_they_are_valid():
    out, calls = _send()
    assert "data" in out and calls


def test_nothing_is_sent_the_day_after_every_price_expires(monkeypatch):
    out, calls = _send(monkeypatch, LAST_DAY + dt.timedelta(days=1))
    assert out == {"error": "no chain model has a current price"}
    assert calls == []
