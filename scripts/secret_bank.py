"""secret_bank.py - the one owner of every secret-shaped pattern list in Pi-Dev-Ops (UNI-2800).

Plain literals only, so a reader can take each list with `ast.literal_eval` without importing
this module (scripts/account_map_secrets.py and scripts/secrets_history_check.py do exactly that and
fail closed when they cannot find a name). Nothing here runs code at import, loads a file or
raises. Stdlib only, Python 3.9 safe: it is imported by the server, by scripts and by the mesh
node runner.

Three detection lists, each byte-identical to the list it replaced:
  SCANNER_PATTERNS        was app/server/scanner.py _SECRET_PATTERNS           (pattern, title, severity)
  TRANSCRIPT_PATTERNS     was scripts/sync_claude_sessions.py _SECRET_PATTERNS (pattern, tag)
  SECRETS_CHECK_PATTERNS  was scripts/secrets_check.py _SECRET_PATTERNS        (pattern, title, SEVERITY)
Detection stays with each caller's own list, so finding titles, fingerprints and counts do not move.

REDACTION_BANK is used only by mesh/run_steps.py. It is a literal list of (pattern, tag):
two additions first (a private-key block through its END line, and an unquoted connection URI
with a password), then every TRANSCRIPT_PATTERNS entry, then each SECRETS_CHECK_PATTERNS regex
not already present. Every tag is unique, so deleting any entry changes REQUIRED_TAGS coverage.
All callers import this module as `scripts.secret_bank`, never by bare name.
"""
from __future__ import annotations

# -- detection list 1: app/server/scanner.py (a733d64f lines 104-115) -----------------------------
SCANNER_PATTERNS: list[tuple[str, str, str]] = [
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

# -- detection list 2: scripts/sync_claude_sessions.py (a733d64f lines 46-63) ----------------------
TRANSCRIPT_PATTERNS: list[tuple[str, str]] = [
    (r"sk-ant-oat[0-9A-Za-z\-_]{20,}", "ANTHROPIC_OAUTH"),      # not in secrets_check
    (r"sk-ant-api[0-9A-Za-z\-_]{20,}", "ANTHROPIC_API"),
    (r"AIza[0-9A-Za-z\-_]{20,}", "GOOGLE_API"),                 # not in secrets_check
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

# -- detection list 3: scripts/secrets_check.py (a733d64f lines 80-103) --------------------------
SECRETS_CHECK_PATTERNS: list[tuple[str, str, str]] = [
    (r"sk-ant-api[0-9A-Za-z\-_]{30,}", "Anthropic API key", "CRITICAL"),
    (r"ghp_[0-9A-Za-z]{36}", "GitHub personal access token", "CRITICAL"),
    (r"lin_api_[0-9A-Za-z]{40}", "Linear API key", "CRITICAL"),
    (r"AKIA[0-9A-Z]{16}", "AWS access key ID", "CRITICAL"),
    (r"sk-[a-zA-Z0-9]{48}", "OpenAI API key", "CRITICAL"),
    (r"-----BEGIN (RSA|EC|DSA|OPENSSH) PRIVATE KEY-----", "Private key in source", "CRITICAL"),
    (r"(?i)(password|passwd|pwd)\s*=\s*['\"][^'\"\n]{8,}['\"]", "Hardcoded password", "HIGH"),
    (r"(?i)(secret|api_key|apikey|token)\s*=\s*['\"][^'\"\n]{8,}['\"]", "Hardcoded secret", "HIGH"),
    (r"(?i)bearer\s+[0-9a-zA-Z\-._~+/]{20,}", "Bearer token in source", "HIGH"),
    (r"(?i)(?:db|database)_?(?:url|uri|connection)\s*=\s*['\"]postgresql://[^'\"]+['\"]",
     "DB connection string", "HIGH"),
    # ── Added 2026-08-02. The previous ten shapes omitted the three with the most reach in
    # this estate, so an all-clear could only ever have meant "clean for ten shapes":
    #   - a Supabase service-role JWT bypasses RLS on every fenced production database; it is
    #     the one key that makes row-level security irrelevant
    #   - a live Stripe key is billing
    #   - a Telegram bot token is the notification bus, which is also the approval channel
    (r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}",
     "JWT (Supabase service-role/anon key or similar)", "CRITICAL"),
    (r"\b(sk|rk)_live_[0-9A-Za-z]{16,}", "Stripe LIVE secret key", "CRITICAL"),
    (r"\b(sk|rk)_test_[0-9A-Za-z]{16,}", "Stripe test secret key", "HIGH"),
    (r"\b\d{8,10}:AA[0-9A-Za-z_-]{32,}", "Telegram bot token", "CRITICAL"),
]

# -- REDACTION_BANK (UNI-2800 L3): used only by mesh/run_steps.py. A plain literal, in this order. --
# 1-2 are the additions (UNI-2800, reshaped in review rounds 1-3 so the pattern is the whole credential shape):
# a PEM block whose label holds PRIVATE KEY, any case, through the rest of the END line of the same label; only a
# line that starts (after spaces) with that END header closes it, otherwise it runs to the end of the field. Then
# a credential URI is not parsed at all: any whitespace-bounded token holding "://" with an "@" after it is
# redacted whole, from the token start to the next whitespace. It starts only at a token start, finds the first
# "://" once (lookahead capture replayed by backreference: an atomic group on Python 3.9) and checks for "@" once,
# so it is linear in time. Known limit: a raw (not percent-encoded) space inside a password splits the token.
# 3 onward: each TRANSCRIPT_PATTERNS entry with its own tag, then each SECRETS_CHECK_PATTERNS regex not
# already present, under a tag written here. SCANNER_PATTERNS adds none: all ten are in the list above.
# The two JWT entries are not parsed either (UNI-2800 lead ruling before review round 3): a whitespace-or-symbol
# bounded token of base64url characters and dots that holds `eyJ` plus 10 base64url characters (for the service
# role: `.eyJ` plus 10) is redacted whole. This covers every match of the detection pattern, and also an unsigned
# JWT, a short signature and a two-segment token, which the detection shape misses. It starts only at a token start
# and finds `eyJ` with one lazy scan, then takes the token with a lookahead capture replayed by backreference (an
# atomic group in Python 3.9), so it is linear. tests/test_secret_bank.py checks coverage and the token rule.
REDACTION_BANK: list[tuple[str, str]] = [
    (r"(?si)-----BEGIN ((?:[A-Z0-9]+ )*)PRIVATE KEY((?: [A-Z0-9]+)*)-----.*?(?:\n[ \t]*-----END \1PRIVATE KEY\2-----[^\n]*|\Z)", "PRIVATE_KEY_BLOCK"),
    (r"(?<!\S)(?=(\S*?://))\1(?=\S*@)\S*", "CONNECTION_URI"),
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
    (r"(?<![A-Za-z0-9_\-.])(?=[A-Za-z0-9_\-.]*?eyJ[A-Za-z0-9_\-]{10})(?=([A-Za-z0-9_\-.]+))\1", "JWT"),
    (r"-----BEGIN (?:RSA|EC|DSA|OPENSSH) PRIVATE KEY-----", "PRIVATE_KEY"),
    ('(?i)(?:password|passwd|pwd)\\s*[=:]\\s*[\'\\"]?[^\\s\'\\"]{8,}', "PASSWORD_ASSIGN"),
    ('(?i)(?:secret|api_key|apikey|access_token|auth_token)\\s*[=:]\\s*[\'\\"]?[A-Za-z0-9\\-._~+/]{12,}', "SECRET_ASSIGN"),
    (r"(?i)bearer\s+[0-9a-zA-Z\-._~+/]{20,}", "BEARER"),
    (r"sk-ant-api[0-9A-Za-z\-_]{30,}", "ANTHROPIC_API_KEY_30"),
    (r"ghp_[0-9A-Za-z]{36}", "GITHUB_PAT_36"),
    (r"lin_api_[0-9A-Za-z]{40}", "LINEAR_API_KEY_40"),
    (r"-----BEGIN (RSA|EC|DSA|OPENSSH) PRIVATE KEY-----", "PRIVATE_KEY_HEADER"),
    ('(?i)(password|passwd|pwd)\\s*=\\s*[\'\\"][^\'\\"\\n]{8,}[\'\\"]', "PASSWORD_QUOTED"),
    ('(?i)(secret|api_key|apikey|token)\\s*=\\s*[\'\\"][^\'\\"\\n]{8,}[\'\\"]', "SECRET_QUOTED"),
    ('(?i)(?:db|database)_?(?:url|uri|connection)\\s*=\\s*[\'\\"]postgresql://[^\'\\"]+[\'\\"]', "DB_CONNECTION_STRING"),
    (r"(?<![A-Za-z0-9_.-])(?=[A-Za-z0-9_.-]*?\.eyJ[A-Za-z0-9_-]{10})(?=([A-Za-z0-9_.-]+))\1", "JWT_SERVICE_ROLE"),
    (r"\b(sk|rk)_live_[0-9A-Za-z]{16,}", "STRIPE_LIVE_KEY"),
    (r"\b(sk|rk)_test_[0-9A-Za-z]{16,}", "STRIPE_TEST_KEY"),
    (r"\b\d{8,10}:AA[0-9A-Za-z_-]{32,}", "TELEGRAM_BOT_TOKEN"),
]

REQUIRED_TAGS: tuple[str, ...] = (
    "PRIVATE_KEY_BLOCK",
    "CONNECTION_URI",
    "ANTHROPIC_OAUTH",
    "ANTHROPIC_API",
    "GOOGLE_API",
    "GITHUB_PAT",
    "GITHUB_OAUTH",
    "GITHUB_FINE_PAT",
    "LINEAR_API",
    "SLACK_TOKEN",
    "AWS_KEY",
    "STRIPE_LIVE",
    "OPENAI_API",
    "JWT",
    "PRIVATE_KEY",
    "PASSWORD_ASSIGN",
    "SECRET_ASSIGN",
    "BEARER",
    "ANTHROPIC_API_KEY_30",
    "GITHUB_PAT_36",
    "LINEAR_API_KEY_40",
    "PRIVATE_KEY_HEADER",
    "PASSWORD_QUOTED",
    "SECRET_QUOTED",
    "DB_CONNECTION_STRING",
    "JWT_SERVICE_ROLE",
    "STRIPE_LIVE_KEY",
    "STRIPE_TEST_KEY",
    "TELEGRAM_BOT_TOKEN",
)


def bank_complete() -> bool:
    """True only when REDACTION_BANK holds every tag in REQUIRED_TAGS. Pure; never raises."""
    try:
        present = {tag for _pattern, tag in REDACTION_BANK}
        return bool(REQUIRED_TAGS) and all(tag in present for tag in REQUIRED_TAGS)
    except (TypeError, ValueError):
        return False
