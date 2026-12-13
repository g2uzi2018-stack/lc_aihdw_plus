"""Small immutable result objects for datasheet fetching and evidence."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class DatasheetDocumentFetch:
    """One validated byte payload and the URL identity observed for it."""

    locator_url: str
    resolved_url: str
    content: bytes
    content_type: str | None
    content_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "locator_url": self.locator_url,
            "resolved_url": self.resolved_url,
            "content_type": self.content_type,
            "content_sha256": self.content_sha256,
            "size_bytes": len(self.content),
        }


@dataclass(frozen=True, slots=True)
class DatasheetDocumentResolution:
    """Document identity without retaining the PDF bytes in serialization."""

    locator_url: str
    resolved_url: str
    content_type: str | None
    content_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class DatasheetEvidence:
    id: str
    url: str
    content_sha256: str
    page: int
    excerpt: str
    matched_terms: tuple[str, ...]
    retrieved_at: str
    section: str
    table: str
    test_conditions: str

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["matched_terms"] = list(self.matched_terms)
        return value


@dataclass(frozen=True, slots=True)
class DatasheetEvidenceResult:
    """The same fetched bytes' identity and bounded evidence pages."""

    document: DatasheetDocumentFetch
    evidence: tuple[DatasheetEvidence, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "document": self.document.to_dict(),
            "evidence": [item.to_dict() for item in self.evidence],
        }
