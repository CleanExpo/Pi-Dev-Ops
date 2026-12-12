"""Committed expected data for tests/test_secret_bank.py (UNI-2800 D3): the three lists exactly as they
stood at a733d64f, the two additions, and the tag chosen for every pattern the bank took from
secrets_check. Samples never come from the live bank, so deleting a live entry cannot also delete its test."""
from __future__ import annotations

EXPECTED_SCANNER = [
    (r"sk-ant-api[0-9A-Za-z\-_]{30,}", "Anthropic API key", "critical"),
    (r"ghp_[0-9A-Za-z]{36}", "GitHub personal access token", "critical"),
    (r"lin_api_[0-9A-Za-z]{40}", "Linear API key", "critical"),
    (r"AKIA[0-9A-Z]{16}", "AWS access key ID", "critical"),
    (r"sk-[a-zA-Z0-9]{48}", "OpenAI API key", "critical"),
    (r"(?i)(password|passwd|pwd)\s*=\s*['\"][^'\"\n]{8,}['\"]", "Hardcoded password", "high"),
    (r"(?i)(secret|api_key|apikey|token)\s*=\s*['\"][^'\"\n]{8,}['\"]", "Hardcoded secret", "high"),
    (r"-----BEGIN (RSA|EC|DSA|OPENSSH) PRIVATE KEY-----", "Private key in source", "critical"),
    (r"(?i)bearer\s+[0-9a-zA-Z\-._~+/]{20,}", "Bearer token in source", "high"),
    (r"(?i)(?:db|database)_?(?:url|uri|connection)\s*=\s*['\"]postgresql://[^'\"]+['\"]", "DB connection string", "high"),
]

EXPECTED_TRANSCRIPT = [
    (r"sk-ant-oat[0-9A-Za-z\-_]{20,}", "ANTHROPIC_OAUTH"),
    (r"sk-ant-api[0-9A-Za-z\-_]{20,}", "ANTHROPIC_API"),
    (r"AIza[0-9A-Za-z\-_]{20,}", "GOOGLE_API"),
    (r"ghp_[0-9A-Za-z]{30,}", "GITHUB_PAT"),
    (r"gho_[0-9A-Za-z]{30,}", "GITHUB_OAUTH"),
    (r"github_pat_[0-9A-Za-z_]{30,}", "GITHUB_FINE_PAT"),
    (r"lin_api_[0-9A-Za-z]{30,}", "LINEAR_API"),
    (r"xox[baprs]-[0-9A-Za-z\-]{10,}", "SLACK_TOKEN"),
    (r"AKIA[0-9A-Z]{16}", "AWS_KEY"),
    (r"(?:sk|rk|pk)_live_[0-9A-Za-z]{20,}", "STRIPE_LIVE"),
    (r"sk-[a-zA-Z0-9]{48}", "OPENAI_API"),
    (r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}", "JWT"),
    (r"-----BEGIN (?:RSA|EC|DSA|OPENSSH) PRIVATE KEY-----", "PRIVATE_KEY"),
    (r"(?i)(?:password|passwd|pwd)\s*[=:]\s*['\"]?[^\s'\"]{8,}", "PASSWORD_ASSIGN"),
    (r"(?i)(?:secret|api_key|apikey|access_token|auth_token)\s*[=:]\s*['\"]?[A-Za-z0-9\-._~+/]{12,}", "SECRET_ASSIGN"),
    (r"(?i)bearer\s+[0-9a-zA-Z\-._~+/]{20,}", "BEARER"),
]

EXPECTED_SECRETS_CHECK = [
    (r"sk-ant-api[0-9A-Za-z\-_]{30,}", "Anthropic API key", "CRITICAL"),
    (r"ghp_[0-9A-Za-z]{36}", "GitHub personal access token", "CRITICAL"),
    (r"lin_api_[0-9A-Za-z]{40}", "Linear API key", "CRITICAL"),
    (r"AKIA[0-9A-Z]{16}", "AWS access key ID", "CRITICAL"),
    (r"sk-[a-zA-Z0-9]{48}", "OpenAI API key", "CRITICAL"),
    (r"-----BEGIN (RSA|EC|DSA|OPENSSH) PRIVATE KEY-----", "Private key in source", "CRITICAL"),
    (r"(?i)(password|passwd|pwd)\s*=\s*['\"][^'\"\n]{8,}['\"]", "Hardcoded password", "HIGH"),
    (r"(?i)(secret|api_key|apikey|token)\s*=\s*['\"][^'\"\n]{8,}['\"]", "Hardcoded secret", "HIGH"),
    (r"(?i)bearer\s+[0-9a-zA-Z\-._~+/]{20,}", "Bearer token in source", "HIGH"),
    (r"(?i)(?:db|database)_?(?:url|uri|connection)\s*=\s*['\"]postgresql://[^'\"]+['\"]", "DB connection string", "HIGH"),
    (r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}", "JWT (Supabase service-role/anon key or similar)", "CRITICAL"),
    (r"\b(sk|rk)_live_[0-9A-Za-z]{16,}", "Stripe LIVE secret key", "CRITICAL"),
    (r"\b(sk|rk)_test_[0-9A-Za-z]{16,}", "Stripe test secret key", "HIGH"),
    (r"\b\d{8,10}:AA[0-9A-Za-z_-]{32,}", "Telegram bot token", "CRITICAL"),
]

# The bank holds these two detection patterns in their linear-time form (UNI-2800 review). Each covers every match
# of the original and only redacts a token that contains one; tests/test_secret_bank.py checks both on a corpus.
LINEAR_FORMS = {
    r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}":
        r"(?<![A-Za-z0-9_\-])(?=[A-Za-z0-9_\-]*?eyJ[A-Za-z0-9_\-]{10})(?=([A-Za-z0-9_\-]+))\1\.(?=([A-Za-z0-9_\-]{10,}))\2\.[A-Za-z0-9_\-]{10,}",
    r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}":
        r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*?eyJ[A-Za-z0-9_-]{10})(?=([A-Za-z0-9_-]+))\1\.eyJ(?=([A-Za-z0-9_-]{10,}))\2\.[A-Za-z0-9_-]{20,}",
}

KEY_BLOCK = r"(?s)-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----.*?(?:-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----|\Z)"
CONNECTION_URI = r"(?i)\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@\x27\x22<>]{1,128}:[^\s@\x27\x22<>/]{1,256}@[^\s\x27\x22<>]{1,256}"
ADDITIONS = [(KEY_BLOCK, "PRIVATE_KEY_BLOCK"), (CONNECTION_URI, "CONNECTION_URI")]
# tag for each secrets_check pattern that is not already in the transcript list
NEW_TAGS = {
    r"sk-ant-api[0-9A-Za-z\-_]{30,}": "ANTHROPIC_API_KEY_30",
    r"ghp_[0-9A-Za-z]{36}": "GITHUB_PAT_36",
    r"lin_api_[0-9A-Za-z]{40}": "LINEAR_API_KEY_40",
    r"-----BEGIN (RSA|EC|DSA|OPENSSH) PRIVATE KEY-----": "PRIVATE_KEY_HEADER",
    r"(?i)(password|passwd|pwd)\s*=\s*['\"][^'\"\n]{8,}['\"]": "PASSWORD_QUOTED",
    r"(?i)(secret|api_key|apikey|token)\s*=\s*['\"][^'\"\n]{8,}['\"]": "SECRET_QUOTED",
    r"(?i)(?:db|database)_?(?:url|uri|connection)\s*=\s*['\"]postgresql://[^'\"]+['\"]": "DB_CONNECTION_STRING",
    r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}": "JWT_SERVICE_ROLE",
    r"\b(sk|rk)_live_[0-9A-Za-z]{16,}": "STRIPE_LIVE_KEY",
    r"\b(sk|rk)_test_[0-9A-Za-z]{16,}": "STRIPE_TEST_KEY",
    r"\b\d{8,10}:AA[0-9A-Za-z_-]{32,}": "TELEGRAM_BOT_TOKEN",
}


def expected_bank():
    """The L3 order: additions, transcript entries, then secrets_check then scanner regexes not yet present."""
    bank = list(ADDITIONS) + [(p, t) for p, t in EXPECTED_TRANSCRIPT]
    seen = {p for p, _ in bank}
    for entry in EXPECTED_SECRETS_CHECK + EXPECTED_SCANNER:
        if entry[0] not in seen:
            seen.add(entry[0])
            bank.append((entry[0], NEW_TAGS[entry[0]]))
    return [(LINEAR_FORMS.get(p, p), t) for p, t in bank]
