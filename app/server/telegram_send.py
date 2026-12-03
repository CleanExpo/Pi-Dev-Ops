"""Telegram alert sending for the webhook routes, kept off the request path. Not a route itself."""
import json
import logging
import threading
import urllib.request as _ur

log = logging.getLogger(__name__)


def telegram_send(token: str, chat_id: int | str, text: str) -> None:
    """Fire-and-forget: send on a daemon thread so a slow Telegram API never stalls the event loop."""
    try:
        threading.Thread(target=telegram_post, args=(token, chat_id, text), daemon=True).start()
    except RuntimeError as exc:
        log.warning("Telegram alert not sent, could not start a thread: %s", exc)


def telegram_post(token: str, chat_id: int | str, text: str) -> None:
    """Blocking send via the Telegram Bot API; failures are logged, never raised."""
    payload = json.dumps({"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}).encode()
    req = _ur.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with _ur.urlopen(req, timeout=8):
            pass
    except Exception as exc:
        log.warning("Telegram reply failed: %s", exc)
