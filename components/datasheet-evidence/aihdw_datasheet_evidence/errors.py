"""Shared exception taxonomy for secure fetching and evidence extraction."""

from __future__ import annotations


class DatasheetEvidenceError(ValueError):
    """Base error for this unit."""


class DatasheetResponseError(DatasheetEvidenceError):
    """The provider response violates a deterministic contract."""


class DatasheetIdentityError(DatasheetResponseError):
    """A URL, redirect, or catalog page is not bound to the requested part."""


class IncompleteResponseBodyError(DatasheetResponseError):
    """The response ended before its declared body length."""

    def __init__(self, received: int, expected: int) -> None:
        super().__init__(
            f"incomplete response body: received {received} bytes, expected {expected}"
        )
        self.received = received
        self.expected = expected


class IncompletePdfError(DatasheetResponseError):
    """A PDF-looking body has no terminal EOF marker."""


class ResponseTooLargeError(DatasheetResponseError):
    """A response exceeded its hard memory bound."""


class DatasheetUnavailableError(DatasheetEvidenceError):
    """The requested datasheet could not be fetched or bound."""


class EmptyDatasheetError(DatasheetEvidenceError):
    """The fetched body is empty."""


class UnextractableDatasheetError(DatasheetEvidenceError):
    """The PDF cannot provide usable extractable text."""


class DatasheetResolutionError(DatasheetEvidenceError):
    """Fetched bytes or document metadata violates the resolver contract."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str,
        locator_url: str,
        resolved_url: str | None = None,
        content_type: str | None = None,
        content_sha256: str | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.locator_url = locator_url
        self.resolved_url = resolved_url
        self.content_type = content_type
        self.content_sha256 = content_sha256
