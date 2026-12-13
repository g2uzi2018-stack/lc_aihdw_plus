"""Small redaction helpers for safe diagnostics.

Unlike the source application, these helpers never inspect environment
variables or credential stores.  Query strings are omitted from diagnostic
URLs and only stable hashes are retained for correlation.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.strip().encode("utf-8")).hexdigest()


def redact_url(value: str) -> str:
    """Keep provider and safe catalog basename while dropping query/fragment."""

    try:
        parts = urlsplit(value)
    except ValueError:
        return "invalid://redacted"
    scheme = parts.scheme.casefold() if parts.scheme.casefold() in {"http", "https"} else "https"
    host = (parts.hostname or "unknown").casefold()
    basename = parts.path.rsplit("/", 1)[-1]
    safe_basename = basename if re.fullmatch(r"_?C\d+\.(?:pdf|html)", basename, re.I) else "redacted"
    return f"{scheme}://{host}/.../{safe_basename}"[:256]
