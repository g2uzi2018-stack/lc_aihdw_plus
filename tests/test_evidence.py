import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import httpx
import pymupdf
from aihdw_datasheet_evidence import (
    DatasheetDownloader,
    DatasheetEvidenceProvider,
    DatasheetIdentityError,
    SqlitePdfCache,
    UnextractableDatasheetError,
    extract_evidence_from_bytes,
    select_lcsc_datasheet_candidate,
)
from aihdw_datasheet_evidence.fetcher import _url_identity_is_compatible


class Evidence(unittest.TestCase):
    def test_identity(self):
        for filename, expected in [
            ("C123.pdf", True),
            ("abc_C123.pdf", True),
            ("abc_C456.pdf", False),
            ("file.pdf", False),
            ("abc_C456.pdf?productCode=C123", False),
        ]:
            self.assertEqual(
                _url_identity_is_compatible("https://lcsc.com/" + filename, "C123"), expected
            )
        url = "https://datasheet.lcsc.com/catalog/vendor_C123.pdf"
        self.assertEqual(select_lcsc_datasheet_candidate(url, lcsc_id="C123"), url)

    def test_only_actual_datasheet_links_are_candidates(self):
        base = "https://datasheet.lcsc.com/catalog/"
        for name in ("vendor_ISO1050DUBR_C123.pdf", "2108_ADI_IEC61000-part_C123.pdf"):
            url = base + name
            for suffix in ("", ")", ",", ".", ";"):
                self.assertEqual(select_lcsc_datasheet_candidate(url + suffix, lcsc_id="C123"), url)
        for name in ("part_C123.pdf.zip", "part_C123.pdf.html", "vendor_RoHS_C123.pdf",
                     "REACH_C123.pdf", "vendor_ISO_9001_C123.pdf", "vendor_IEC_60000_C123.pdf"):
            link = f'<a href="{base}{name}">link</a>'
            with self.subTest(name=name), self.assertRaises(DatasheetIdentityError):
                select_lcsc_datasheet_candidate(link, lcsc_id="C123")
        pdf = base + "part.pdf?productCode=C123"
        html = f'<a href="{base}RoHS.pdf?productCode=C123"></a><a href="{pdf}"></a>'
        self.assertEqual(select_lcsc_datasheet_candidate(html, lcsc_id="C123"), pdf)

    def test_redirect_ends_fetch(self):
        calls = []

        def handler(request):
            calls.append(request.url)
            return httpx.Response(302, headers={"Location": "https://example.org/other.pdf"})

        provider = DatasheetDownloader(transport=httpx.MockTransport(handler), max_attempts=1)
        self.assertIsNone(provider.download("https://example.org/a.pdf"))
        self.assertEqual(len(calls), 1)

    def test_short_pin_and_excerpt_bounds(self):
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text(
                (25, 40),
                "between\n" + ("data and long text about power on this page\n" * 38) + "EN",
                fontsize=9,
            )
            data = doc.tobytes()
        result = extract_evidence_from_bytes(data, "source", ["between", "EN"])
        self.assertEqual(result[0].matched_terms, ("between",))
        self.assertEqual(extract_evidence_from_bytes(data, "source", ["IN"]), ())
        result = extract_evidence_from_bytes(data, "source", ["EN"])
        self.assertTrue(result[0].excerpt.endswith("EN"))
        self.assertNotIn("between", result[0].excerpt)

    def test_cache_does_not_store_query(self):
        with TemporaryDirectory() as t, SqlitePdfCache(Path(t) / "db") as cache:
            url = "https://example.com/file?private=xyz"
            cache.cache_pdf(url, b"pdf")
            self.assertEqual(cache.get_cached_pdf(url), b"pdf")
            self.assertEqual(cache.conn.execute("SELECT url FROM pdf_cache").fetchone()[0], "")

    def test_excerpt_edges_do_not_turn_partial_words_into_pin_names(self):
        doc = MagicMock(needs_pass=False, page_count=1)
        page = MagicMock()
        doc.__iter__.return_value = [page]
        for text in (
            "between".ljust(1198) + "ENABLE and EN",
            "EN".ljust(98) + "OPEN".ljust(402) + "between" + " data" * 200,
        ):
            page.get_text.return_value = text
            with self.subTest(edge=text[:7]), patch.object(pymupdf, "open", return_value=doc):
                result = extract_evidence_from_bytes(
                    b"sample", "source", ["between", "EN"], priority_terms=["between"]
                )
                self.assertEqual(result[0].matched_terms, ("between",))

    def test_cache_cannot_hide_conflicting_content_type(self):
        with pymupdf.open() as doc:
            for _ in range(3):
                doc.new_page().insert_text((25, 40), "Pin functions")
            data = doc.tobytes()

        def handler(request):
            return httpx.Response(200, content=data, headers={"Content-Type": "text/plain"})

        provider = DatasheetEvidenceProvider(DatasheetDownloader(transport=httpx.MockTransport(handler)))
        for _ in range(2):
            with self.assertRaisesRegex(UnextractableDatasheetError, "response is not a PDF"):
                provider.fetch_and_extract("https://example.org/part.pdf", ["Pin functions"])
