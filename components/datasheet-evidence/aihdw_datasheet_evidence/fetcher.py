"""Secure, bounded datasheet URL resolution and PDF downloading."""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape as html_unescape
import ipaddress
import logging
import math
import re
import time
from typing import Any, Callable, TypeVar
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx

from .cache import MemoryPdfCache, PdfCache
from .errors import (
    DatasheetIdentityError,
    DatasheetResponseError,
    DatasheetUnavailableError,
    IncompletePdfError,
    IncompleteResponseBodyError,
    ResponseTooLargeError,
)
from .models import DatasheetDocumentFetch
from .security import redact_url, sha256_text


logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/pdf,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept-Encoding": "identity",
}

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_SECONDS = 1.0
MAX_PDF_BYTES = 64 * 1024 * 1024
MAX_RESOLVER_BYTES = 4 * 1024 * 1024
MAX_RESOLUTION_CANDIDATES = 128
_TRANSIENT_HTTP_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})

_LCSC_SHORT_PATH_RE = re.compile(r"/datasheet/C(\d+)\.pdf", re.I)
# .pdf 必须在路径末尾，不能从 .pdf.zip 等链接截出并不存在的地址。
_PDF_URL_RE = re.compile(r'https?://[^"\'\\\s<>?#]+?\.pdf(?=[?#"\'\\\s<>),;]|\.(?!\w)|\Z)(?:\?[^"\'\\\s<>]*)?', re.I)
_CATALOG_PDF_BASENAME_RE = re.compile(r"(?:^|_)(C[0-9]+)\.pdf\Z", re.I)
_NON_DATASHEET_PATH_RE = re.compile(
    r"(?:certificate|certification|\b(?:iso|iec)(?:[-_ %]|\d)|_(?:iso|iec)[-_ %]|"
    r"(?:\b|_)(?:rohs|reach)(?:\b|_)|declaration[-_ %]of[-_ %]conformity)",
    re.I,
)
_INCOMPLETE_BODY_RE = re.compile(r"received\s+(\d+)\s+bytes?,\s*expected\s+(\d+)", re.I)
_T = TypeVar("_T")

ProgressCallback = Callable[..., None]
DiagnosticCollector = Callable[[dict[str, object]], None]


class _BodyReadError(Exception):
    def __init__(self, cause: Exception, *, received: int, expected: int | None) -> None:
        super().__init__(str(cause))
        self.cause = cause
        self.received = received
        self.expected = expected


@dataclass(slots=True)
class _ResolutionCandidate:
    index: int
    url: str
    url_sha256: str
    redacted_url: str
    identity_source: str
    identity_lcsc_id: str | None
    document_identity_sha256: str
    tier: int | None
    outcome: str = "rejected"
    rejection_code: str | None = None

    def diagnostic(self) -> dict[str, object]:
        return {
            "index": self.index,
            "url_sha256": self.url_sha256,
            "redacted_url": self.redacted_url,
            "identity_source": self.identity_source,
            "identity_lcsc_id": self.identity_lcsc_id,
            "document_identity_sha256": self.document_identity_sha256,
            "outcome": self.outcome,
            "rejection_code": self.rejection_code,
        }


@dataclass(frozen=True, slots=True)
class _DownloadResult:
    content: bytes
    resolved_url: str
    content_type: str | None


def normalize_lcsc_id(value: str | None) -> str | None:
    normalized = (value or "").strip().upper()
    if normalized and not normalized.startswith("C"):
        normalized = f"C{normalized}"
    return normalized or None


def _provider_name(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "unknown").casefold()[:128]
    except ValueError:
        return "unknown"


def _trusted_lcsc_host(hostname: str | None) -> bool:
    host = (hostname or "").casefold().rstrip(".")
    return host == "lcsc.com" or host.endswith(".lcsc.com")


def _lcsc_short_url_id(url: str) -> str | None:
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if (
        parts.scheme.casefold() not in {"http", "https"}
        or (parts.hostname or "").casefold() != "www.lcsc.com"
        or parts.username is not None
        or parts.password is not None
    ):
        return None
    match = _LCSC_SHORT_PATH_RE.fullmatch(parts.path)
    return f"C{match.group(1)}" if match is not None else None


def _catalog_path_lcsc_id(url: str) -> str | None:
    try:
        basename = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    except ValueError:
        return None
    match = _CATALOG_PDF_BASENAME_RE.search(basename)
    return match.group(1).upper() if match is not None else None


def _product_code_identities(url: str) -> tuple[set[str], bool]:
    try:
        query_items = parse_qsl(
            urlsplit(url).query,
            keep_blank_values=True,
            strict_parsing=False,
        )
    except ValueError:
        return set(), True
    values = [
        value.strip().upper()
        for key, value in query_items
        if key.strip().casefold() == "productcode"
    ]
    if not values:
        return set(), False
    invalid = any(re.fullmatch(r"C\d+", value) is None for value in values)
    return set(values), invalid


def _document_identity_sha256(url: str) -> str:
    try:
        normalized_path = unquote(urlsplit(url).path).strip().casefold()
    except ValueError:
        normalized_path = "invalid"
    return sha256_text(normalized_path)


def _classify_resolution_candidate(
    url: str,
    *,
    index: int,
    lcsc_id: str,
) -> _ResolutionCandidate:
    candidate = _ResolutionCandidate(
        index=index,
        url=url,
        url_sha256=sha256_text(url),
        redacted_url=redact_url(url),
        identity_source="none",
        identity_lcsc_id=None,
        document_identity_sha256=_document_identity_sha256(url),
        tier=None,
    )
    try:
        parts = urlsplit(url)
    except ValueError:
        candidate.rejection_code = "invalid_candidate_url"
        return candidate
    if parts.scheme.casefold() != "https":
        candidate.rejection_code = "non_https_url"
        return candidate
    if parts.username is not None or parts.password is not None:
        candidate.rejection_code = "url_userinfo_not_allowed"
        return candidate
    if not _trusted_lcsc_host(parts.hostname):
        candidate.rejection_code = "untrusted_provider"
        return candidate
    decoded_path = unquote(parts.path).casefold()
    if _NON_DATASHEET_PATH_RE.search(decoded_path) is not None:
        candidate.identity_source = "document_marker"
        candidate.rejection_code = "non_datasheet_document"
        return candidate

    product_codes, invalid_product_code = _product_code_identities(url)
    path_lcsc_id = _catalog_path_lcsc_id(url)
    if invalid_product_code:
        candidate.identity_source = "product_code_query"
        candidate.rejection_code = "invalid_product_code"
        return candidate
    if len(product_codes) > 1:
        candidate.identity_source = "product_code_query"
        candidate.rejection_code = "conflicting_product_code"
        return candidate
    if product_codes:
        product_code = next(iter(product_codes))
        candidate.identity_source = "product_code_query"
        candidate.identity_lcsc_id = product_code
        if product_code != lcsc_id:
            candidate.rejection_code = "candidate_lcsc_mismatch"
            return candidate
        if path_lcsc_id is not None and path_lcsc_id != lcsc_id:
            candidate.rejection_code = "conflicting_explicit_identity"
            return candidate
        candidate.tier = 0
        return candidate
    if path_lcsc_id is not None:
        candidate.identity_source = "catalog_path_lcsc_id"
        candidate.identity_lcsc_id = path_lcsc_id
        if path_lcsc_id != lcsc_id:
            candidate.rejection_code = "candidate_lcsc_mismatch"
            return candidate
        candidate.tier = 1
        return candidate
    candidate.rejection_code = "identity_unbound"
    return candidate


def _extract_pdf_candidate_urls(html: str) -> list[str]:
    normalized_html = html_unescape(html).replace("\\/", "/").replace("\\u0026", "&")
    return list(dict.fromkeys(match.strip() for match in _PDF_URL_RE.findall(normalized_html) if match.strip()))


def _resolution_diagnostic(
    candidates: list[_ResolutionCandidate],
    *,
    lcsc_id: str,
    candidate_count: int,
    candidates_truncated: bool,
    valid_candidate_count: int,
    selected: _ResolutionCandidate | None,
    outcome: str,
    rejection_code: str | None,
) -> dict[str, object]:
    return {
        "kind": "datasheet_url_resolution",
        "provider": "www.lcsc.com",
        "operation": "classify_datasheet_candidates",
        "lcsc_id": lcsc_id,
        "candidate_count": candidate_count,
        "valid_candidate_count": valid_candidate_count,
        "candidates_truncated": candidates_truncated,
        "candidates": [candidate.diagnostic() for candidate in candidates],
        "outcome": outcome,
        "rejection_code": rejection_code,
        "selected_candidate_index": selected.index if selected else None,
        "selected_url_sha256": selected.url_sha256 if selected else None,
        "selected_identity_source": selected.identity_source if selected else None,
    }


def _select_lcsc_datasheet_candidate(
    html: str,
    *,
    lcsc_id: str,
    diagnostic_collector: DiagnosticCollector | None,
) -> str:
    urls = _extract_pdf_candidate_urls(html)
    visible_urls = urls[:MAX_RESOLUTION_CANDIDATES]
    candidates = [
        _classify_resolution_candidate(url, index=index, lcsc_id=lcsc_id)
        for index, url in enumerate(visible_urls, start=1)
    ]
    if len(urls) > MAX_RESOLUTION_CANDIDATES:
        _emit_diagnostic(
            diagnostic_collector,
            _resolution_diagnostic(
                candidates,
                lcsc_id=lcsc_id,
                candidate_count=len(urls),
                candidates_truncated=True,
                valid_candidate_count=0,
                selected=None,
                outcome="failed",
                rejection_code="candidate_limit_exceeded",
            ),
        )
        raise DatasheetIdentityError("product page contains too many PDF candidates")

    product_code_matches = [candidate for candidate in candidates if candidate.tier == 0]
    path_matches = [candidate for candidate in candidates if candidate.tier == 1]
    winning = product_code_matches or path_matches
    if not winning:
        rejection_code = "no_pdf_candidates" if not candidates else "no_exact_candidate"
        _emit_diagnostic(
            diagnostic_collector,
            _resolution_diagnostic(
                candidates,
                lcsc_id=lcsc_id,
                candidate_count=len(urls),
                candidates_truncated=False,
                valid_candidate_count=0,
                selected=None,
                outcome="failed",
                rejection_code=rejection_code,
            ),
        )
        raise DatasheetIdentityError("product page has no exact datasheet binding for requested LCSC ID")

    winning_tier = winning[0].tier
    for candidate in candidates:
        if candidate.tier is not None and candidate.tier != winning_tier:
            candidate.rejection_code = "lower_priority_identity_source"

    document_groups: dict[str, list[_ResolutionCandidate]] = {}
    for candidate in winning:
        document_groups.setdefault(candidate.document_identity_sha256, []).append(candidate)
    if len(document_groups) != 1:
        for candidate in winning:
            candidate.rejection_code = "conflicting_exact_candidates"
        _emit_diagnostic(
            diagnostic_collector,
            _resolution_diagnostic(
                candidates,
                lcsc_id=lcsc_id,
                candidate_count=len(urls),
                candidates_truncated=False,
                valid_candidate_count=len(document_groups),
                selected=None,
                outcome="failed",
                rejection_code="conflicting_exact_candidates",
            ),
        )
        raise DatasheetIdentityError("product page has conflicting exact datasheet bindings")

    selected_group = next(iter(document_groups.values()))
    selected = selected_group[0]
    selected.outcome = "selected"
    selected.rejection_code = None
    for duplicate in selected_group[1:]:
        duplicate.rejection_code = "duplicate_exact_candidate"
    _emit_diagnostic(
        diagnostic_collector,
        _resolution_diagnostic(
            candidates,
            lcsc_id=lcsc_id,
            candidate_count=len(urls),
            candidates_truncated=False,
            valid_candidate_count=1,
            selected=selected,
            outcome="selected",
            rejection_code=None,
        ),
    )
    return selected.url


def select_lcsc_datasheet_candidate(
    html: str,
    *,
    lcsc_id: str,
    diagnostic_collector: DiagnosticCollector | None = None,
) -> str:
    """Public offline wrapper for exact LCSC product-page candidate selection."""

    normalized = normalize_lcsc_id(lcsc_id)
    if normalized is None:
        raise ValueError("lcsc_id is required")
    return _select_lcsc_datasheet_candidate(
        html,
        lcsc_id=normalized,
        diagnostic_collector=diagnostic_collector,
    )


def _emit_progress(callback: ProgressCallback | None, **details: object) -> None:
    if callback is None:
        return
    try:
        callback(**details)
    except Exception as exc:
        logger.warning("datasheet progress callback failed: %s", type(exc).__name__)


def _emit_diagnostic(collector: DiagnosticCollector | None, record: dict[str, object]) -> None:
    if collector is None:
        return
    try:
        collector(record)
    except Exception as exc:
        logger.warning("datasheet diagnostic collector failed: %s", type(exc).__name__)


def _declared_body_length(response: httpx.Response) -> int | None:
    content_encoding = response.headers.get("content-encoding", "").strip().casefold()
    if content_encoding not in {"", "identity"}:
        return None
    value = response.headers.get("content-length")
    if value is None:
        return None
    if re.fullmatch(r"\d+", value.strip()) is None:
        raise DatasheetResponseError("invalid Content-Length header")
    return int(value)


def _read_complete_body(response: httpx.Response, *, max_bytes: int) -> tuple[bytes, int | None]:
    expected = _declared_body_length(response)
    buffer = bytearray()
    try:
        for chunk in response.iter_bytes():
            if len(buffer) + len(chunk) > max_bytes:
                raise ResponseTooLargeError(f"response exceeds {max_bytes} byte limit")
            buffer.extend(chunk)
    except ResponseTooLargeError:
        raise
    except Exception as exc:
        raise _BodyReadError(exc, received=len(buffer), expected=expected) from exc
    if expected is not None and len(buffer) != expected:
        raise IncompleteResponseBodyError(len(buffer), expected)
    return bytes(buffer), expected


def validate_pdf_bytes(data: bytes) -> bytes:
    """Validate size, non-HTML response, PDF signature and terminal EOF."""

    if not isinstance(data, bytes):
        raise TypeError("PDF data must be bytes")
    if len(data) > MAX_PDF_BYTES:
        raise ResponseTooLargeError(f"PDF exceeds {MAX_PDF_BYTES} byte limit")
    first_bytes = data[:500].lower()
    if b"<!doctype html" in first_bytes or b"<html" in first_bytes:
        raise DatasheetResponseError("response is HTML, not PDF")
    if b"access denied" in first_bytes:
        raise DatasheetResponseError("response contains access denied")
    if len(data) < 1024:
        raise DatasheetResponseError("response is too small to be a datasheet PDF")
    if not data.startswith(b"%PDF-"):
        raise DatasheetResponseError("response has no PDF signature")
    if b"%%EOF" not in data[-4096:]:
        raise IncompletePdfError("PDF has no terminal EOF marker")
    return data


def _exception_details(
    exc: Exception,
    *,
    received: int | None,
    expected: int | None,
) -> tuple[str, int | None, int | None, Exception]:
    cause = exc
    if isinstance(exc, _BodyReadError):
        cause = exc.cause
        received = exc.received
        expected = exc.expected
    if isinstance(cause, IncompleteResponseBodyError):
        received = cause.received
        expected = cause.expected
    match = _INCOMPLETE_BODY_RE.search(str(cause))
    if match is not None:
        received = int(match.group(1))
        expected = int(match.group(2))
    return type(cause).__name__, received, expected, cause


def _is_retryable(exc: Exception) -> bool:
    cause = exc.cause if isinstance(exc, _BodyReadError) else exc
    if isinstance(
        cause,
        (
            httpx.RemoteProtocolError,
            httpx.TimeoutException,
            httpx.NetworkError,
            IncompleteResponseBodyError,
            IncompletePdfError,
        ),
    ):
        return True
    return isinstance(cause, httpx.HTTPStatusError) and cause.response.status_code in _TRANSIENT_HTTP_STATUS


def _run_http_operation(
    client: httpx.Client,
    url: str,
    *,
    operation: str,
    lcsc_id: str | None,
    timeout: float,
    max_attempts: int,
    backoff_seconds: float,
    max_bytes: int,
    body_handler: Callable[[bytes], _T],
    sleep_fn: Callable[[float], None],
    progress: ProgressCallback | None,
    diagnostic_collector: DiagnosticCollector | None,
    response_validator: Callable[[httpx.Response], None] | None = None,
    metadata: dict[str, Any] | None = None,
) -> _T | None:
    provider = _provider_name(url)
    redacted = redact_url(url)
    url_hash = sha256_text(url)
    for attempt in range(1, max_attempts + 1):
        _emit_progress(
            progress,
            phase="request",
            provider=provider,
            operation=operation,
            lcsc_id=lcsc_id,
            attempt=attempt,
            max_attempts=max_attempts,
            timeout=timeout,
            url_sha256=url_hash,
        )
        status: int | None = None
        received: int | None = None
        expected: int | None = None
        try:
            with client.stream(
                "GET",
                url,
                headers={"Referer": "https://www.lcsc.com/"} if _trusted_lcsc_host(urlsplit(url).hostname) else {},
            ) as response:
                status = response.status_code
                if metadata is not None:
                    metadata["resolved_url"] = str(response.url)
                    metadata["content_type"] = response.headers.get("content-type")
                if response.is_redirect:
                    raise DatasheetIdentityError(
                        "datasheet redirects are not followed; provide the final verified HTTPS URL"
                    )
                response.raise_for_status()
                if response_validator is not None:
                    response_validator(response)
                data, expected = _read_complete_body(response, max_bytes=max_bytes)
            received = len(data)
            result = body_handler(data)
        except Exception as exc:
            exception_type, received, expected, _cause = _exception_details(
                exc,
                received=received,
                expected=expected,
            )
            retrying = attempt < max_attempts and _is_retryable(exc)
            backoff = backoff_seconds * (2 ** (attempt - 1)) if retrying else 0.0
            _emit_diagnostic(
                diagnostic_collector,
                {
                    "kind": "datasheet_http_attempt",
                    "provider": provider,
                    "operation": operation,
                    "lcsc_id": lcsc_id,
                    "url_sha256": url_hash,
                    "redacted_url": redacted,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "timeout_seconds": timeout,
                    "outcome": "retrying" if retrying else "failed",
                    "exception_type": exception_type,
                    "received_bytes": received,
                    "expected_bytes": expected,
                    "backoff_seconds": backoff,
                    "http_status": status,
                },
            )
            logger.warning(
                "datasheet request failed provider=%s operation=%s attempt=%d/%d type=%s retrying=%s",
                provider,
                operation,
                attempt,
                max_attempts,
                exception_type,
                retrying,
            )
            if not retrying:
                return None
            sleep_fn(backoff)
            continue

        _emit_diagnostic(
            diagnostic_collector,
            {
                "kind": "datasheet_http_attempt",
                "provider": provider,
                "operation": operation,
                "lcsc_id": lcsc_id,
                "url_sha256": url_hash,
                "redacted_url": redacted,
                "attempt": attempt,
                "max_attempts": max_attempts,
                "timeout_seconds": timeout,
                "outcome": "accepted",
                "exception_type": None,
                "received_bytes": received,
                "expected_bytes": expected,
                "backoff_seconds": 0.0,
                "http_status": status,
            },
        )
        return result
    return None


def _resolve_lcsc_url(
    client: httpx.Client,
    lcsc_id: str,
    *,
    timeout: float,
    max_attempts: int,
    backoff_seconds: float,
    sleep_fn: Callable[[float], None],
    progress: ProgressCallback | None,
    diagnostic_collector: DiagnosticCollector | None,
) -> str | None:
    product_url = f"https://www.lcsc.com/product-detail/_{lcsc_id}.html"

    def resolve(html_bytes: bytes) -> str:
        html = html_bytes.decode("utf-8", errors="replace")
        return _select_lcsc_datasheet_candidate(
            html,
            lcsc_id=lcsc_id,
            diagnostic_collector=diagnostic_collector,
        )

    def validate_product_page(response: httpx.Response) -> None:
        for hop in (*response.history, response):
            try:
                parts = urlsplit(str(hop.url))
            except ValueError as exc:
                raise DatasheetIdentityError("invalid product page redirect URL") from exc
            basename = unquote(parts.path.rsplit("/", 1)[-1])
            match = re.fullmatch(r"_?(C\d+)\.html", basename, re.I)
            if (
                parts.scheme.casefold() != "https"
                or (parts.hostname or "").casefold() != "www.lcsc.com"
                or parts.username is not None
                or parts.password is not None
                or match is None
                or match.group(1).upper() != lcsc_id
            ):
                raise DatasheetIdentityError(
                    "product page redirect identity does not match requested LCSC ID"
                )

    return _run_http_operation(
        client,
        product_url,
        operation="resolve_datasheet_url",
        lcsc_id=lcsc_id,
        timeout=timeout,
        max_attempts=max_attempts,
        backoff_seconds=backoff_seconds,
        max_bytes=MAX_RESOLVER_BYTES,
        body_handler=resolve,
        sleep_fn=sleep_fn,
        progress=progress,
        diagnostic_collector=diagnostic_collector,
        response_validator=validate_product_page,
    )


def _url_identity_is_compatible(url: str, lcsc_id: str | None) -> bool:
    if lcsc_id is None:
        return True
    product_codes, invalid_product_code = _product_code_identities(url)
    if invalid_product_code or len(product_codes) > 1:
        return False
    path_lcsc_id = _catalog_path_lcsc_id(url)
    explicit_ids = set(product_codes)
    if path_lcsc_id is not None:
        explicit_ids.add(path_lcsc_id)
    return explicit_ids == {lcsc_id}


def _validate_resolved_pdf_response(
    response: httpx.Response,
    *,
    lcsc_id: str,
    document_identity_sha256: str,
) -> None:
    for hop in (*response.history, response):
        hop_url = str(hop.url)
        try:
            parts = urlsplit(hop_url)
        except ValueError as exc:
            raise DatasheetIdentityError("invalid datasheet redirect URL") from exc
        if (
            parts.scheme.casefold() != "https"
            or parts.username is not None
            or parts.password is not None
            or not _trusted_lcsc_host(parts.hostname)
            or _NON_DATASHEET_PATH_RE.search(unquote(parts.path).casefold()) is not None
            or not _url_identity_is_compatible(hop_url, lcsc_id)
            or _document_identity_sha256(hop_url) != document_identity_sha256
        ):
            raise DatasheetIdentityError(
                "datasheet redirect does not preserve selected document identity"
            )


def _validate_locator_url(url: str) -> None:
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise DatasheetIdentityError("invalid datasheet URL") from exc
    if parts.scheme.casefold() != "https":
        raise DatasheetIdentityError("datasheet URL must use HTTPS")
    if parts.username is not None or parts.password is not None:
        raise DatasheetIdentityError("datasheet URL userinfo is not allowed")
    hostname = (parts.hostname or "").casefold().rstrip(".")
    if not hostname:
        raise DatasheetIdentityError("datasheet URL hostname is required")
    if hostname == "localhost" or hostname.endswith((".localhost", ".local")):
        raise DatasheetIdentityError("local datasheet hosts are not allowed")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise DatasheetIdentityError("non-public datasheet IP addresses are not allowed")


def _is_pdf_content_type(content_type: str | None) -> bool:
    """允许缺失类型，显式声明的类型须与提取器要求一致。"""
    if not isinstance(content_type, str) or not content_type.strip():
        return True
    return content_type.split(";", 1)[0].strip().casefold() == "application/pdf"


def _read_valid_cache(cache: PdfCache, cache_key: str) -> bytes | None:
    cached = cache.get_cached_pdf(cache_key)
    if cached is None:
        return None
    try:
        return validate_pdf_bytes(bytes(cached))
    except (DatasheetResponseError, TypeError) as exc:
        logger.warning("discarding invalid cached PDF: %s", type(exc).__name__)
        delete_cached = getattr(cache, "delete_cached_pdf", None)
        if callable(delete_cached):
            delete_cached(cache_key)
        return None


def _download_datasheet_result(
    url: str,
    timeout: float = 60,
    *,
    cache: PdfCache | None = None,
    lcsc_id: str | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
    transport: httpx.BaseTransport | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    progress: ProgressCallback | None = None,
    diagnostic_collector: DiagnosticCollector | None = None,
) -> _DownloadResult | None:
    if not isinstance(url, str) or not url.strip():
        logger.warning("datasheet URL is empty")
        return None
    url = url.strip()
    if (
        not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or not math.isfinite(float(timeout))
        or timeout <= 0
    ):
        raise ValueError("timeout must be a finite positive number")
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or not 1 <= max_attempts <= 5:
        raise ValueError("max_attempts must be an integer from 1 to 5")
    if (
        not isinstance(backoff_seconds, (int, float))
        or isinstance(backoff_seconds, bool)
        or not math.isfinite(float(backoff_seconds))
        or backoff_seconds < 0
        or (max_attempts > 1 and backoff_seconds == 0)
    ):
        raise ValueError("backoff_seconds must be finite and positive when retrying")
    _validate_locator_url(url)

    normalized_lcsc_id = normalize_lcsc_id(lcsc_id)
    short_url_lcsc_id = _lcsc_short_url_id(url)
    if short_url_lcsc_id is not None:
        if normalized_lcsc_id is not None and normalized_lcsc_id != short_url_lcsc_id:
            logger.error("datasheet URL LCSC identity mismatch")
            return None
        normalized_lcsc_id = normalized_lcsc_id or short_url_lcsc_id
    if not _url_identity_is_compatible(url, normalized_lcsc_id):
        logger.error("datasheet URL identity mismatch")
        return None

    cache_obj: PdfCache = cache if cache is not None else MemoryPdfCache()
    if short_url_lcsc_id is None:
        cached = _read_valid_cache(cache_obj, url)
        if cached is not None:
            return _DownloadResult(cached, url, None)

    client_kwargs: dict[str, object] = {
        "headers": HEADERS,
        "timeout": httpx.Timeout(float(timeout)),
        # Redirects are intentionally rejected before a second request.  A
        # post-hoc check would be too late to prevent a redirect-based SSRF.
        "follow_redirects": False,
        "http2": True,
    }
    if transport is not None:
        client_kwargs["transport"] = transport
    cache_key = url
    fetch_url = url
    response_validator: Callable[[httpx.Response], None] | None = None
    metadata: dict[str, Any] = {}

    with httpx.Client(**client_kwargs) as client:
        if short_url_lcsc_id is not None and normalized_lcsc_id is not None:
            resolved = _resolve_lcsc_url(
                client,
                normalized_lcsc_id,
                timeout=float(timeout),
                max_attempts=max_attempts,
                backoff_seconds=float(backoff_seconds),
                sleep_fn=sleep_fn,
                progress=progress,
                diagnostic_collector=diagnostic_collector,
            )
            if resolved is None:
                logger.error("no LCSC datasheet candidate resolved")
                return None
            if not _url_identity_is_compatible(resolved, normalized_lcsc_id):
                logger.error("resolved datasheet URL identity mismatch")
                return None
            fetch_url = resolved
            selected_document_identity = _document_identity_sha256(resolved)
            cache_key = f"lcsc-resolved://{normalized_lcsc_id}/{sha256_text(resolved)}"
            cached = _read_valid_cache(cache_obj, cache_key)
            if cached is not None:
                return _DownloadResult(cached, resolved, None)
            response_validator = lambda response: _validate_resolved_pdf_response(
                response,
                lcsc_id=normalized_lcsc_id,
                document_identity_sha256=selected_document_identity,
            )

        data = _run_http_operation(
            client,
            fetch_url,
            operation="download_datasheet",
            lcsc_id=normalized_lcsc_id,
            timeout=float(timeout),
            max_attempts=max_attempts,
            backoff_seconds=float(backoff_seconds),
            max_bytes=MAX_PDF_BYTES,
            body_handler=validate_pdf_bytes,
            sleep_fn=sleep_fn,
            progress=progress,
            diagnostic_collector=diagnostic_collector,
            response_validator=response_validator,
            metadata=metadata,
        )
    if data is None:
        return None
    resolved_url = str(metadata.get("resolved_url") or fetch_url)
    content_type = metadata.get("content_type")
    if not isinstance(content_type, str):
        content_type = None
    # 缓存只保留字节，不能让下次提取丢失明确冲突的响应类型。
    if _is_pdf_content_type(content_type):
        cache_obj.cache_pdf(cache_key, data)
    logger.info("downloaded %d validated datasheet bytes from %s", len(data), redact_url(resolved_url))
    return _DownloadResult(data, resolved_url, content_type)


def download_datasheet(
    url: str,
    timeout: float = 60,
    *,
    cache: PdfCache | None = None,
    lcsc_id: str | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
    transport: httpx.BaseTransport | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    progress: ProgressCallback | None = None,
    diagnostic_collector: DiagnosticCollector | None = None,
) -> bytes | None:
    """Download one complete, bounded, integrity-checked PDF."""

    result = _download_datasheet_result(
        url,
        timeout,
        cache=cache,
        lcsc_id=lcsc_id,
        max_attempts=max_attempts,
        backoff_seconds=backoff_seconds,
        transport=transport,
        sleep_fn=sleep_fn,
        progress=progress,
        diagnostic_collector=diagnostic_collector,
    )
    return result.content if result is not None else None


def fetch_datasheet(
    url: str,
    timeout: float = 60,
    *,
    cache: PdfCache | None = None,
    lcsc_id: str | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
    transport: httpx.BaseTransport | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    progress: ProgressCallback | None = None,
    diagnostic_collector: DiagnosticCollector | None = None,
) -> DatasheetDocumentFetch:
    """Fetch once and return bytes plus the exact SHA used by downstream parsing."""

    result = _download_datasheet_result(
        url,
        timeout,
        cache=cache,
        lcsc_id=lcsc_id,
        max_attempts=max_attempts,
        backoff_seconds=backoff_seconds,
        transport=transport,
        sleep_fn=sleep_fn,
        progress=progress,
        diagnostic_collector=diagnostic_collector,
    )
    if result is None:
        raise DatasheetUnavailableError("no validated datasheet was obtained")
    return DatasheetDocumentFetch(
        locator_url=url.strip(),
        resolved_url=result.resolved_url,
        content=result.content,
        content_type=result.content_type,
        content_sha256=sha256_bytes(result.content),
    )


def sha256_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


class DatasheetDownloader:
    """Reusable downloader retaining an injected cache and transport policy."""

    def __init__(
        self,
        *,
        cache: PdfCache | None = None,
        timeout: float = 60,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        progress: ProgressCallback | None = None,
        diagnostic_collector: DiagnosticCollector | None = None,
    ) -> None:
        self.cache: PdfCache = cache if cache is not None else MemoryPdfCache()
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self.transport = transport
        self.sleep_fn = sleep_fn
        self.progress = progress
        self.diagnostic_collector = diagnostic_collector

    def fetch(self, url: str, *, lcsc_id: str | None = None) -> DatasheetDocumentFetch:
        return fetch_datasheet(
            url,
            self.timeout,
            cache=self.cache,
            lcsc_id=lcsc_id,
            max_attempts=self.max_attempts,
            backoff_seconds=self.backoff_seconds,
            transport=self.transport,
            sleep_fn=self.sleep_fn,
            progress=self.progress,
            diagnostic_collector=self.diagnostic_collector,
        )

    def download(self, url: str, *, lcsc_id: str | None = None) -> bytes | None:
        try:
            return self.fetch(url, lcsc_id=lcsc_id).content
        except DatasheetUnavailableError:
            return None
