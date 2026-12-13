"""独立的数据手册下载与有界证据工具单元。"""

from .cache import MemoryPdfCache, NullPdfCache, PdfCache, SqlitePdfCache
from .errors import (
    DatasheetEvidenceError,
    DatasheetIdentityError,
    DatasheetResponseError,
    DatasheetUnavailableError,
    EmptyDatasheetError,
    IncompletePdfError,
    IncompleteResponseBodyError,
    ResponseTooLargeError,
    UnextractableDatasheetError,
)
from .evidence import (
    DatasheetEvidenceProvider,
    extract_evidence_from_bytes,
    fetch_and_extract,
)
from .fetcher import (
    DEFAULT_BACKOFF_SECONDS,
    DEFAULT_MAX_ATTEMPTS,
    HEADERS,
    MAX_PDF_BYTES,
    DatasheetDownloader,
    fetch_datasheet,
    download_datasheet,
    normalize_lcsc_id,
    select_lcsc_datasheet_candidate,
    sha256_bytes,
    validate_pdf_bytes,
)
from .models import (
    DatasheetDocumentFetch,
    DatasheetDocumentResolution,
    DatasheetEvidence,
    DatasheetEvidenceResult,
)

__all__ = [
    "DEFAULT_BACKOFF_SECONDS",
    "DEFAULT_MAX_ATTEMPTS",
    "DatasheetDocumentFetch",
    "DatasheetDocumentResolution",
    "DatasheetDownloader",
    "DatasheetEvidence",
    "DatasheetEvidenceError",
    "DatasheetEvidenceProvider",
    "DatasheetEvidenceResult",
    "DatasheetIdentityError",
    "DatasheetResponseError",
    "DatasheetUnavailableError",
    "EmptyDatasheetError",
    "HEADERS",
    "IncompletePdfError",
    "IncompleteResponseBodyError",
    "MAX_PDF_BYTES",
    "MemoryPdfCache",
    "NullPdfCache",
    "PdfCache",
    "ResponseTooLargeError",
    "SqlitePdfCache",
    "UnextractableDatasheetError",
    "download_datasheet",
    "extract_evidence_from_bytes",
    "fetch_and_extract",
    "fetch_datasheet",
    "normalize_lcsc_id",
    "select_lcsc_datasheet_candidate",
    "sha256_bytes",
    "validate_pdf_bytes",
]

__version__ = "0.1.0"
