"""Redaction rules for logs, audit metadata and error details.

Anything that could carry a credential or a connection string is removed
*before* serialisation; nothing is redacted after the fact.

Scope: this module implements the *single* text path used by every
serialisation point (JSON formatter, text formatter, error payloads, audit
metadata), so credentials and SQL literal values are handled identically
everywhere.

Limitation: pattern-based redaction is **defence in depth, not a guarantee**.
It reduces accidental leakage; it cannot prove the absence of secrets. The
binding rules remain "never build messages from raw credentials" and "never
return internal diagnostics to clients".
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

#: Header / field names that are always redacted (case-insensitive).
SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "password",
        "passwd",
        "pwd",
        "secret",
        "client_secret",
        "appsecret",
        "app_secret",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "apikey",
        "appkey",
        "app_key",
        "x-lr-appkey",
        "private_key",
        "database_url",
        "dsn",
        "connection_string",
        "session_id",
        "x-api-key",
    }
)

#: Substrings that mark a key as sensitive even when not listed exactly.
SENSITIVE_FRAGMENTS = (
    "password",
    "secret",
    "token",
    "credential",
    "private_key",
    "apikey",
    "api_key",
)

# ``scheme://user:password@host`` → drop the password.
_URL_WITH_CREDENTIALS = re.compile(
    r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*://)(?P<user>[^:/@\s]+):(?P<pw>[^@/\s]+)@"
)
# ``password=...`` / ``pwd: ...`` style fragments inside free text.
_INLINE_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|appkey)\b(\s*[:=]\s*)(\S+)"
)

_MAX_STRING = 500

# --- SQL statement handling -------------------------------------------------
# Policy (docs/architecture/error-handling.md §3): statement *shape* is allowed
# in internal diagnostics because it is what makes an ERROR log actionable,
# but SQL is NEVER returned to an API client, and literal values inside a
# statement are redacted so credentials/params cannot leak.
#
# The detector is deliberately narrow: it requires SQL *structure* after the
# keyword so ordinary prose ("update the record", "10 EA with batch B1") is
# never mistaken for a statement and mangled.
_SQL_START = re.compile(
    r"(?is)("
    r"\bselect\b\s+\S"
    r"|\binsert\s+into\b"
    r"|\bupdate\s+\S+\s+set\b"
    r"|\bdelete\s+from\b"
    r"|\bwith\s+\S+\s+as\b"
    r"|\balter\s+table\b"
    r"|\bcreate\s+table\b"
    r"|\bdrop\s+table\b"
    r"|\btruncate\s+table\b"
    r")"
)
_SQL_STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
_SQL_NUMERIC_LITERAL = re.compile(r"(?<=[=(,\s])\b\d+(?:\.\d+)?\b")

LOOKS_LIKE_SQL = _SQL_START


def contains_sql(value: str) -> bool:
    """Heuristic: does this text look like it contains a SQL statement?"""
    return bool(_SQL_START.search(value))


def redact_sql(value: str) -> str:
    """Redact literal values inside SQL while keeping the statement shape.

    ``SELECT * FROM t WHERE pwd = 'hunter2' AND id = 42``
      -> ``SELECT * FROM t WHERE pwd = '[REDACTED]' AND id = [REDACTED]``

    Works **line by line**: only lines that actually contain a statement are
    rewritten. That keeps unrelated text intact — most importantly a traceback's
    ``File "...", line 12`` frames must not have their line numbers redacted
    just because the final exception message happens to contain SQL.

    Clients never receive SQL at all; this only shapes internal diagnostics.
    """
    if not contains_sql(value):
        return value

    parts: list[str] = []
    for line in value.splitlines(keepends=True):
        if contains_sql(line):
            line = _SQL_STRING_LITERAL.sub("'[REDACTED]'", line)
            line = _SQL_NUMERIC_LITERAL.sub("[REDACTED]", line)
        parts.append(line)
    return "".join(parts)


def is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    if lowered in SENSITIVE_KEYS:
        return True
    camel = lowered.replace("-", "_")
    return any(fragment in camel for fragment in SENSITIVE_FRAGMENTS)


def redact_text(value: str, max_length: int = _MAX_STRING) -> str:
    """Redact credentials and SQL literals from free text.

    This is the single text path used by every serialisation point (JSON
    formatter, text formatter, error payloads, audit metadata), so the same
    rules apply everywhere.

    NOTE: this is pattern-based defence in depth, **not a security guarantee**.
    A determined author can always write a value that does not match any
    pattern; the real guarantees are "never put secrets in messages" and
    "never return internal diagnostics to clients".
    """
    text = _URL_WITH_CREDENTIALS.sub(
        lambda m: f"{m.group('scheme')}{m.group('user')}:{REDACTED}@", value
    )
    text = _INLINE_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    # Only strings that actually look like SQL get their literals removed.
    text = redact_sql(text)
    if len(text) > max_length:
        text = text[:max_length] + "…(truncated)"
    return text


def sanitize(value: Any, *, depth: int = 0) -> Any:
    """Recursively redact a structure so it is safe to serialise."""
    if depth > 6:
        return "[TRUNCATED]"

    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            str_key = str(key)
            out[str_key] = REDACTED if is_sensitive_key(str_key) else sanitize(
                item, depth=depth + 1
            )
        return out

    if isinstance(value, (list, tuple, set)):
        return [sanitize(item, depth=depth + 1) for item in value]

    if isinstance(value, str):
        # Same text path as the formatters: URL credentials, inline secrets and
        # SQL literal values are all removed here.
        return redact_text(value)

    if isinstance(value, (int, float, bool)) or value is None:
        return value

    # Never serialise arbitrary objects (exceptions, Requests, ORM instances…).
    return f"<{type(value).__name__}>"


def safe_traceback(text: str, max_chars: int = 4000) -> str:
    """Truncate and redact a formatted traceback before logging it.

    ``redact_text`` also removes SQL literal values, so a traceback that embeds
    ``SELECT … WHERE pwd = 'hunter2'`` does not leak the literal. Pattern-based
    redaction is defence in depth, not a guarantee.
    """
    cleaned = redact_text(text, max_length=max_chars)
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "…(truncated)"
    return cleaned
