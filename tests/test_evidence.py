import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pymupdf
from aihdw_datasheet_evidence import (
    DatasheetDownloader,
    SqlitePdfCache,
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
