"""Telegram alerts must not block the request that triggers them.

`_telegram_send` is called from async webhook handlers. A slow Telegram API
(up to the 8 s urlopen timeout) used to stall the whole event loop, so every
other request waited too. The send now runs on a background thread.
"""
import threading
from unittest.mock import MagicMock, patch


def test_telegram_send_returns_before_the_http_call_finishes():
    from app.server.routes.webhooks import _telegram_send

    release = threading.Event()
    called = threading.Event()

    def slow_urlopen(req, timeout=None):
        called.set()
        release.wait(5)
        resp = MagicMock()
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    finished = threading.Event()

    def caller():
        _telegram_send("tok", 1, "hello")
        finished.set()

    with patch("urllib.request.urlopen", side_effect=slow_urlopen):
        t = threading.Thread(target=caller, daemon=True)
        t.start()
        returned_early = finished.wait(1)
        release.set()
        assert called.wait(2), "the message was never sent"
    assert returned_early, "_telegram_send blocked the caller until Telegram answered"


def test_alert_texts_carry_no_emoji():
    import inspect
    import re

    from app.server.routes import webhooks

    # Only the messages this module SENDS; emoji it parses from incoming data stay.
    pattern = re.compile("[\u2600-\u27BF\U0001F300-\U0001FAFF]")
    for fn in (webhooks._handle_ack_alert, webhooks._handle_workflow_run):
        assert not pattern.search(inspect.getsource(fn)), fn.__name__


def test_thread_start_failure_is_logged_not_raised(caplog):
    import logging

    from app.server.routes.webhooks import _telegram_send

    with patch("threading.Thread.start", side_effect=RuntimeError("cannot start new thread")), \
         caplog.at_level(logging.WARNING):
        _telegram_send("tok", 1, "hello")
    assert any("cannot start new thread" in r.getMessage() for r in caplog.records)
