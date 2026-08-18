#!/usr/bin/env python3
"""Unit tests for media-worker/fetchers/pdf_born.py (IV2-3-2). No network:
requests.Session.get is mocked throughout, matching
test_fetchers_article_units.py's own "no network in tests" discipline. Run
directly:
    python3 /app/test_fetchers_pdf_born_units.py
"""
import unittest
from unittest import mock

import requests

from fetchers import pdf_born

PDF_BYTES = b"%PDF-1.4\n%rest of a fake pdf body"
DOCX_BYTES = b"PK\x03\x04rest of a fake ooxml zip"
HTML_BYTES = b"<html><body>404 not found</body></html>"


def _resp(status_code=200, content_chunks=(PDF_BYTES,)):
    r = mock.Mock(spec=requests.Response)
    r.status_code = status_code
    r.iter_content = mock.Mock(return_value=iter(content_chunks))
    return r


class ExtOfTests(unittest.TestCase):
    def test_recognizes_supported_extensions(self):
        self.assertEqual(pdf_born.ext_of("report.pdf"), ".pdf")
        self.assertEqual(pdf_born.ext_of("REPORT.PDF"), ".pdf")
        self.assertEqual(pdf_born.ext_of("https://x.example/a/b.docx"), ".docx")
        self.assertEqual(pdf_born.ext_of("deck.pptx"), ".pptx")

    def test_unsupported_or_missing_extension(self):
        self.assertIsNone(pdf_born.ext_of("notes.txt"))
        self.assertIsNone(pdf_born.ext_of(""))
        self.assertIsNone(pdf_born.ext_of(None))


class FromUploadTests(unittest.TestCase):
    def test_valid_pdf_upload(self):
        result = pdf_born.from_upload(PDF_BYTES, "report.pdf")
        self.assertEqual(result, {"content": PDF_BYTES, "ext": ".pdf"})

    def test_valid_docx_upload(self):
        result = pdf_born.from_upload(DOCX_BYTES, "notes.docx")
        self.assertEqual(result["ext"], ".docx")

    def test_unsupported_extension_rejected(self):
        with self.assertRaises(pdf_born.FatalContentError):
            pdf_born.from_upload(PDF_BYTES, "report.txt")

    def test_empty_body_rejected(self):
        with self.assertRaises(pdf_born.FatalContentError):
            pdf_born.from_upload(b"", "report.pdf")

    def test_html_masquerading_as_pdf_rejected(self):
        with self.assertRaises(pdf_born.FatalContentError):
            pdf_born.from_upload(HTML_BYTES, "report.pdf")


class FromUrlTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(requests.Session, "get")
        self.mock_get = patcher.start()
        self.addCleanup(patcher.stop)

    def test_valid_pdf_fetch(self):
        self.mock_get.return_value = _resp(200, (PDF_BYTES,))
        result = pdf_born.from_url("https://x.example/report.pdf")
        self.assertEqual(result, {"content": PDF_BYTES, "ext": ".pdf"})

    def test_unsupported_url_extension_rejected_before_any_request(self):
        with self.assertRaises(pdf_born.FatalContentError):
            pdf_born.from_url("https://x.example/report.txt")
        self.mock_get.assert_not_called()

    def test_html_masquerading_as_pdf_rejected(self):
        self.mock_get.return_value = _resp(200, (HTML_BYTES,))
        with self.assertRaises(pdf_born.FatalContentError):
            pdf_born.from_url("https://x.example/report.pdf")

    def test_5xx_is_retryable(self):
        self.mock_get.return_value = _resp(503)
        with self.assertRaises(pdf_born.RetryableError):
            pdf_born.from_url("https://x.example/report.pdf")

    def test_4xx_is_fatal_permission(self):
        self.mock_get.return_value = _resp(404)
        with self.assertRaises(pdf_born.FatalPermissionError):
            pdf_born.from_url("https://x.example/report.pdf")

    def test_timeout_is_retryable(self):
        self.mock_get.side_effect = requests.Timeout("timed out")
        with self.assertRaises(pdf_born.RetryableError):
            pdf_born.from_url("https://x.example/report.pdf")

    def test_connection_error_is_retryable(self):
        self.mock_get.side_effect = requests.ConnectionError("boom")
        with self.assertRaises(pdf_born.RetryableError):
            pdf_born.from_url("https://x.example/report.pdf")

    def test_empty_body_rejected(self):
        self.mock_get.return_value = _resp(200, ())
        with self.assertRaises(pdf_born.FatalContentError):
            pdf_born.from_url("https://x.example/report.pdf")

    def test_download_exceeding_cap_rejected(self):
        big_chunk = b"%PDF-1.4" + b"x" * (pdf_born.MAX_DOWNLOAD_BYTES)
        self.mock_get.return_value = _resp(200, (big_chunk,))
        with self.assertRaises(pdf_born.FatalContentError):
            pdf_born.from_url("https://x.example/report.pdf")


if __name__ == "__main__":
    unittest.main()
