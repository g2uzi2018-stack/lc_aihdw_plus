"""Bounded PyMuPDF evidence extraction with a single-fetch high-level path."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import re
from typing import Any, Callable

import pymupdf as fitz

from .errors import (
    DatasheetEvidenceError,
    DatasheetResolutionError,
    DatasheetUnavailableError,
    EmptyDatasheetError,
    UnextractableDatasheetError,
)
from .fetcher import DatasheetDownloader
from .models import (
    DatasheetDocumentFetch,
    DatasheetDocumentResolution,
    DatasheetEvidence,
    DatasheetEvidenceResult,
)


def _pattern(term: str) -> re.Pattern[str]:
    token = re.escape(term)
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,3}", term):
        token = rf"(?<![A-Za-z0-9_]){token}(?![A-Za-z0-9_])"
    return re.compile(token, re.IGNORECASE)


def _matched_excerpt(text: str, anchor: int, limit: int = 1200) -> str:
    start = max(0, anchor - limit // 3)
    end = min(len(text), start + limit)
    if end - start < limit:
        start = max(0, end - limit)
    return text[start:end].strip()


def _normalized_terms(
    terms: list[str] | tuple[str, ...],
    priority_terms: list[str] | tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    normalized_priority = tuple(
        term.strip() for term in priority_terms if isinstance(term, str) and term.strip()
    )
    values = [
        term.strip() for term in terms if isinstance(term, str) and term.strip()
    ]
    seen = {term.casefold() for term in values}
    for term in normalized_priority:
        if term.casefold() not in seen:
            values.append(term)
            seen.add(term.casefold())
    return tuple(values), normalized_priority


def extract_evidence_from_bytes(
    pdf_data: bytes,
    url: str,
    terms: list[str] | tuple[str, ...],
    *,
    priority_terms: list[str] | tuple[str, ...] = (),
    max_pages: int = 3,
    retrieved_at: str | None = None,
) -> tuple[DatasheetEvidence, ...]:
    """Extract bounded keyword evidence from exactly the supplied bytes."""

    if not isinstance(pdf_data, bytes):
        raise TypeError("datasheet byte fetcher must return bytes")
    if not isinstance(url, str) or not url.strip():
        raise ValueError("url must be a non-empty string")
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise ValueError("max_pages must be at least one")
    normalized_terms, normalized_priority = _normalized_terms(terms, priority_terms)
    if not normalized_terms:
        return ()
    if not pdf_data:
        raise EmptyDatasheetError("datasheet download is empty")
    try:
        document = fitz.open(stream=pdf_data, filetype="pdf")
    except (fitz.FileDataError, RuntimeError) as exc:
        raise UnextractableDatasheetError("datasheet is not an extractable PDF") from exc
    try:
        if document.needs_pass or document.page_count == 0:
            raise UnextractableDatasheetError("datasheet is encrypted or has no pages")
        digest = hashlib.sha256(pdf_data).hexdigest()
        url_digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        terms_scope = "\0".join(term.casefold() for term in normalized_terms)
        if normalized_priority:
            terms_scope += "\0priority\0" + "\0".join(
                term.casefold() for term in normalized_priority
            )
        terms_digest = hashlib.sha256(terms_scope.encode("utf-8")).hexdigest()[:16]
        captured_at = retrieved_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        patterns = {term: _pattern(term) for term in normalized_terms}
        priority = {term.casefold() for term in normalized_priority}
        matched_pages: list[tuple[int, str, tuple[str, ...], int]] = []
        any_text = False
        for index, page in enumerate(document, start=1):
            text = page.get_text("text").strip()
            any_text = any_text or bool(text)
            hits = {term: m.start() for term, pattern in patterns.items() if (m := pattern.search(text))}
            if not hits:
                continue
            # Rank only what is actually visible in the bounded excerpt.
            first = min((pos for term, pos in hits.items() if term.casefold() in priority),
                        default=min(hits.values()))
            excerpt = _matched_excerpt(text, first)
            matched = tuple(term for term in hits if patterns[term].search(excerpt))
            if matched:
                priority_hits = sum(len(patterns[t].findall(excerpt)) for t in matched
                                    if t.casefold() in priority)
                matched_pages.append((index, excerpt, matched, priority_hits))
        if not any_text:
            raise UnextractableDatasheetError("datasheet contains no extractable text")

        selected: list[tuple[int, str, tuple[str, ...], int]] = []
        covered_terms: set[str] = set()
        remaining = list(matched_pages)
        priority_pages = [item for item in remaining if item[3] > 0]
        if priority_pages:
            best_priority = max(
                priority_pages,
                key=lambda item: (item[3], len(item[2]), -item[0]),
            )
            selected.append(best_priority)
            covered_terms.update(term.casefold() for term in best_priority[2])
            remaining.remove(best_priority)
        while remaining and len(selected) < max_pages:
            best = max(
                remaining,
                key=lambda item: (
                    len({term.casefold() for term in item[2]} - covered_terms),
                    len(item[2]),
                    -item[0],
                ),
            )
            selected.append(best)
            covered_terms.update(term.casefold() for term in best[2])
            remaining.remove(best)
        return tuple(
            DatasheetEvidence(
                id=f"datasheet:{digest}:{url_digest}:{terms_digest}:p{index}:0",
                url=url,
                content_sha256=digest,
                page=index,
                excerpt=text,
                matched_terms=matched,
                retrieved_at=captured_at,
                section="unknown",
                table="unknown",
                test_conditions="unknown",
            )
            for index, text, matched, _priority_hits in selected
        )
    finally:
        document.close()


class DatasheetEvidenceProvider:
    """Fetch once, then hash and extract evidence from the same bytes.

    For offline callers the first positional argument may be a byte-fetching
    callable, matching the source provider's convenient test seam.  Production
    callers should pass a :class:`DatasheetDownloader`.
    """

    def __init__(
        self,
        downloader: DatasheetDownloader | Callable[[str], bytes] | None = None,
        *,
        max_pages: int = 3,
        document_fetcher: Callable[[str], DatasheetDocumentFetch | dict[str, Any]] | None = None,
    ) -> None:
        if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
            raise ValueError("max_pages must be at least one")
        self.max_pages = max_pages
        self.document_fetcher = document_fetcher
        self.byte_fetcher: Callable[[str], bytes] | None = None
        if callable(downloader) and not hasattr(downloader, "fetch"):
            self.byte_fetcher = downloader
            self.downloader: DatasheetDownloader | None = None
        elif downloader is None:
            self.downloader = DatasheetDownloader()
        else:
            self.downloader = downloader

    def _document_from_content(
        self,
        url: str,
        content: bytes,
        *,
        resolved_url: str | None = None,
        content_type: str | None = None,
    ) -> DatasheetDocumentFetch:
        if not isinstance(content, bytes):
            raise DatasheetResolutionError(
                "datasheet byte fetcher must return bytes",
                reason_code="datasheet_resolver_contract_invalid",
                locator_url=url,
                resolved_url=resolved_url,
                content_type=content_type,
            )
        if not content:
            raise EmptyDatasheetError("datasheet download is empty")
        media_type = (
            content_type.split(";", 1)[0].strip().casefold()
            if isinstance(content_type, str) and content_type.strip()
            else None
        )
        if media_type is not None and media_type != "application/pdf":
            raise DatasheetResolutionError(
                "datasheet response is not a PDF",
                reason_code="datasheet_content_type_not_pdf",
                locator_url=url,
                resolved_url=resolved_url,
                content_type=content_type,
            )
        try:
            document = fitz.open(stream=content, filetype="pdf")
        except (fitz.FileDataError, RuntimeError) as exc:
            raise DatasheetResolutionError(
                "datasheet is not a structurally valid PDF",
                reason_code="datasheet_content_not_pdf",
                locator_url=url,
                resolved_url=resolved_url,
                content_type=content_type,
            ) from exc
        try:
            if document.needs_pass or document.page_count == 0:
                raise DatasheetResolutionError(
                    "datasheet is encrypted or has no pages",
                    reason_code="datasheet_pdf_invalid",
                    locator_url=url,
                    resolved_url=resolved_url,
                    content_type=content_type,
                )
        finally:
            document.close()
        resolved = (resolved_url or url).strip()
        return DatasheetDocumentFetch(
            locator_url=url,
            resolved_url=resolved,
            content=content,
            content_type=content_type,
            content_sha256=hashlib.sha256(content).hexdigest(),
        )

    def _fetch_document(self, url: str, lcsc_id: str | None = None) -> DatasheetDocumentFetch:
        if self.document_fetcher is not None:
            raw = self.document_fetcher(url)
            if isinstance(raw, DatasheetDocumentFetch):
                return self._document_from_content(
                    url,
                    raw.content,
                    resolved_url=raw.resolved_url,
                    content_type=raw.content_type,
                )
            if isinstance(raw, dict):
                return self._document_from_content(
                    url,
                    raw.get("content"),
                    resolved_url=raw.get("resolved_url"),
                    content_type=raw.get("content_type"),
                )
            raise DatasheetResolutionError(
                "datasheet document fetch result is malformed",
                reason_code="datasheet_resolver_contract_invalid",
                locator_url=url,
            )
        if self.byte_fetcher is not None:
            return self._document_from_content(url, self.byte_fetcher(url))
        if self.downloader is None:
            raise DatasheetUnavailableError("no datasheet downloader configured")
        try:
            raw = self.downloader.fetch(url, lcsc_id=lcsc_id)
            return self._document_from_content(
                url, raw.content, resolved_url=raw.resolved_url, content_type=raw.content_type
            )
        except Exception as exc:
            if isinstance(exc, (DatasheetUnavailableError, DatasheetResolutionError)):
                raise
            raise DatasheetUnavailableError(str(exc)) from exc

    def fetch_document(self, url: str, *, lcsc_id: str | None = None) -> DatasheetDocumentFetch:
        """Fetch and validate a document once; the returned bytes are reusable."""

        return self._fetch_document(url, lcsc_id=lcsc_id)

    def _fetch_for_evidence(
        self,
        url: str,
        *,
        lcsc_id: str | None = None,
    ) -> DatasheetDocumentFetch:
        try:
            return self.fetch_document(url, lcsc_id=lcsc_id)
        except DatasheetResolutionError as exc:
            raise UnextractableDatasheetError(str(exc)) from exc

    def resolve_document(
        self,
        url: str,
        *,
        lcsc_id: str | None = None,
    ) -> DatasheetDocumentResolution:
        document = self.fetch_document(url, lcsc_id=lcsc_id)
        return DatasheetDocumentResolution(
            locator_url=document.locator_url,
            resolved_url=document.resolved_url,
            content_type=document.content_type,
            content_sha256=document.content_sha256,
        )

    def get_document_sha256(self, url: str, *, lcsc_id: str | None = None) -> str:
        return self._fetch_for_evidence(url, lcsc_id=lcsc_id).content_sha256

    def get_evidence(
        self,
        url: str,
        terms: list[str] | tuple[str, ...],
        *,
        lcsc_id: str | None = None,
    ) -> tuple[DatasheetEvidence, ...]:
        document = self._fetch_for_evidence(url, lcsc_id=lcsc_id)
        return extract_evidence_from_bytes(
            document.content,
            document.resolved_url,
            terms,
            max_pages=self.max_pages,
        )

    def get_candidate_evidence(
        self,
        url: str,
        terms: list[str] | tuple[str, ...],
        priority_terms: list[str] | tuple[str, ...],
        *,
        lcsc_id: str | None = None,
    ) -> tuple[DatasheetEvidence, ...]:
        document = self._fetch_for_evidence(url, lcsc_id=lcsc_id)
        return extract_evidence_from_bytes(
            document.content,
            document.resolved_url,
            terms,
            priority_terms=priority_terms,
            max_pages=self.max_pages,
        )

    def fetch_and_extract(
        self,
        url: str,
        terms: list[str] | tuple[str, ...],
        *,
        priority_terms: list[str] | tuple[str, ...] = (),
        lcsc_id: str | None = None,
    ) -> DatasheetEvidenceResult:
        """One fetch; its bytes, hash and PyMuPDF evidence stay bound together."""

        document = self._fetch_for_evidence(url, lcsc_id=lcsc_id)
        evidence = extract_evidence_from_bytes(
            document.content,
            document.resolved_url,
            terms,
            priority_terms=priority_terms,
            max_pages=self.max_pages,
        )
        return DatasheetEvidenceResult(document=document, evidence=evidence)


def fetch_and_extract(
    url: str,
    terms: list[str] | tuple[str, ...],
    *,
    priority_terms: list[str] | tuple[str, ...] = (),
    lcsc_id: str | None = None,
    provider: DatasheetEvidenceProvider | None = None,
    downloader: DatasheetDownloader | None = None,
    max_pages: int = 3,
) -> DatasheetEvidenceResult:
    """Convenience high-level API that guarantees a single download."""

    selected = provider or DatasheetEvidenceProvider(
        downloader,
        max_pages=max_pages,
    )
    return selected.fetch_and_extract(
        url,
        terms,
        priority_terms=priority_terms,
        lcsc_id=lcsc_id,
    )
