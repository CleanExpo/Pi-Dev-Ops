"""Planted-secret samples for the UNI-2800 tests. One sample per expected bank entry.

Every body is generated at run time (marker FAKE then random characters), so no real or
realistic secret is ever written down in this public repository, and no two runs share a body.
Each builder returns (text, body): `text` is what gets planted, `body` is the part that must
never survive redaction. Keyed by tag; the tags come from secret_bank_expected.expected_bank().
"""
from __future__ import annotations

import random
import string

_RNG = random.SystemRandom()
UPPER = string.ascii_uppercase + string.digits
ALNUM = string.ascii_letters + string.digits
KEY_HEADERS = ("RSA ", "EC ", "DSA ", "OPENSSH ", "", "ENCRYPTED ")


def body(length, alphabet=ALNUM):
    """FAKE marker, then random characters: unique per call, never realistic."""
    return "FAKE" + "".join(_RNG.choice(alphabet) for _ in range(length - 4))


def key_block(header, with_end=True):
    lines = [body(60, ALNUM + "+/") for _ in range(4)]
    text = "-----BEGIN %sPRIVATE KEY-----\n%s" % (header, "\n".join(lines))
    if with_end:
        text += "\n-----END %sPRIVATE KEY-----" % header
    return text, "\n".join(lines)


def _wrap(fmt, length=24, alphabet=ALNUM):
    secret = body(length, alphabet)
    return fmt % secret, secret


def _jwt(first, second):
    third = body(30)
    secret = "eyJ%s.eyJ%s.%s" % (body(first), body(second), third)
    return secret, third


def _jwt_sample():
    text, third = _jwt(16, 16)
    return text, third


def _telegram():
    secret = body(36, ALNUM + "_-")
    return "123456789:AA" + secret, secret


def _live(kind):
    secret = body(24)
    return "sk_" + kind + "_" + secret, secret


def _uri():
    return _wrap("postgres://svc:%s@db.internal.example:5432/app", 20)


BUILDERS = {
    "PRIVATE_KEY_BLOCK": lambda: key_block("RSA "),
    "CONNECTION_URI": _uri,
    "ANTHROPIC_OAUTH": lambda: _wrap("sk-ant-oat%s", 30),
    "ANTHROPIC_API": lambda: _wrap("sk-ant-api%s", 30),
    "GOOGLE_API": lambda: _wrap("AIza%s", 30),
    "GITHUB_PAT": lambda: _wrap("ghp_%s", 36),
    "GITHUB_OAUTH": lambda: _wrap("gho_%s", 36),
    "GITHUB_FINE_PAT": lambda: _wrap("github_pat_%s", 40, ALNUM + "_"),
    "LINEAR_API": lambda: _wrap("lin_api_%s", 40),
    "SLACK_TOKEN": lambda: _wrap("xoxb-%s", 24, ALNUM + "-"),
    "AWS_KEY": lambda: _wrap("AKIA%s", 16, UPPER),
    "STRIPE_LIVE": lambda: _live("live"),
    "OPENAI_API": lambda: _wrap("sk-%s", 48),
    "JWT": _jwt_sample,
    "PRIVATE_KEY": lambda: key_block("RSA ", with_end=False),
    "PASSWORD_ASSIGN": lambda: _wrap("password: %s", 20),
    "SECRET_ASSIGN": lambda: _wrap("api_key = %s", 24),
    "BEARER": lambda: _wrap("Bearer %s", 30),
    "ANTHROPIC_API_KEY_30": lambda: _wrap("sk-ant-api%s", 44),
    "GITHUB_PAT_36": lambda: _wrap("ghp_%s", 36),
    "LINEAR_API_KEY_40": lambda: _wrap("lin_api_%s", 40),
    "PRIVATE_KEY_HEADER": lambda: key_block("EC ", with_end=False),
    "PASSWORD_QUOTED": lambda: _wrap('password = "%s"', 16),
    "SECRET_QUOTED": lambda: _wrap('token = "%s"', 16),
    "DB_CONNECTION_STRING": lambda: _wrap('db_url = "postgresql://u:%s@h/db"', 16),
    "JWT_SERVICE_ROLE": _jwt_sample,
    "STRIPE_LIVE_KEY": lambda: _live("live"),
    "STRIPE_TEST_KEY": lambda: _live("test"),
    "TELEGRAM_BOT_TOKEN": _telegram,
}


def sample_for(tag):
    return BUILDERS[tag]()
