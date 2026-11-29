"""Authorization header handling — deliberately partial.

The vendor document specifies:

* an ``Authorization`` header of the fixed shape
  ``nonce="…",method="HMAC-SHA256",timestamp="…"``;
* HMAC-SHA256 as the signing method;
* an ordered list of header names that participate in the signature.

The exact canonical string that gets hashed (separators, whether the
``Authorization`` value is the pre- or post-signature form) could not be
confirmed from the vendor document available to this task. Per P0002 §3.4 the
algorithm must therefore NOT be guessed: :func:`verify_signature` raises
``NotImplementedError`` instead of inventing a scheme.

What this module *does* verify is the documented header shape, so a caller
cannot mistake "mock accepts the request" for "the signature is correct".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Header order from the vendor document's "participating headers" table.
SIGNED_HEADER_ORDER = (
    "AUTHORIZATION",
    "HOST",
    "X-LR-APPKEY",
    "X-LR-REQUEST-ID",
    "X-LR-SOURCE",
    "X-LR-TRACE-ID",
    "X-LR-VERSION",
)

SUPPORTED_METHOD = "HMAC-SHA256"

_SHAPE = re.compile(
    r'nonce="(?P<nonce>[^"]*)",\s*method="(?P<method>[^"]*)",\s*timestamp="(?P<timestamp>[^"]*)"'
)


class AuthorizationError(ValueError):
    """The Authorization header is missing or malformed."""


class SignatureVerificationUnavailable(NotImplementedError):
    """HMAC verification is intentionally not implemented (see module docstring)."""


@dataclass(slots=True)
class Authorization:
    nonce: str
    method: str
    timestamp: str


def parse_authorization(value: str | None) -> Authorization:
    if not value:
        raise AuthorizationError("Authorization header is required when auth is enabled")
    match = _SHAPE.fullmatch(value.strip())
    if match is None:
        raise AuthorizationError(
            'Authorization must match nonce="…",method="HMAC-SHA256",timestamp="…"'
        )
    auth = Authorization(**match.groupdict())
    if auth.method != SUPPORTED_METHOD:
        raise AuthorizationError(
            f"unsupported signing method {auth.method!r}; only {SUPPORTED_METHOD} is documented"
        )
    return auth


def verify_signature(*_args, **_kwargs) -> bool:
    """Verify an HMAC-SHA256 signature.

    NOT IMPLEMENTED on purpose. The vendor document does not pin down the
    canonical string closely enough to build a trustworthy implementation, and
    a guessed one would create false confidence. See
    ``docs/research/rcs-v44-contract-mapping.md`` (item AUTH-1).
    """
    raise SignatureVerificationUnavailable(
        "HMAC-SHA256 verification is not implemented: the canonical signing "
        "string could not be confirmed from the vendor document (P0002 §3.4)."
    )
