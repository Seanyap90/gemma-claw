#!/usr/bin/env python3
"""Unit tests for media-worker/fetchers/article.py (IV2-2-1). No network:
requests.get and RobotFileParser are mocked throughout, matching the
backlog's own "no network in tests" scope. Run directly:
    python3 /app/test_fetchers_article_units.py
"""
import unittest
import urllib.error
from unittest import mock

import requests

from fetchers import article


def _resp(status_code=200, text="<html><body>hello</body></html>",
          content_type="text/html; charset=utf-8"):
    r = mock.Mock(spec=requests.Response)
    r.status_code = status_code
    r.text = text
    r.headers = {"Content-Type": content_type}
    return r


class FetchTests(unittest.TestCase):
    def setUp(self):
        # Fail-open robots.txt for every test unless a test overrides it --
        # matches _robots_allows' own read-failure fail-open behavior, and
        # keeps these tests focused on fetch()'s own logic.
        patcher = mock.patch.object(article, "_robots_allows", return_value=True)
        self.mock_robots = patcher.start()
        self.addCleanup(patcher.stop)

    def test_successful_fetch_returns_html_and_no_warnings(self):
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp()):
            result = article.fetch("https://example.com/doc")
        self.assertEqual(result["html"], "<html><body>hello</body></html>")
        self.assertEqual(result["warnings"], [])

    def test_timeout_raises_retryable(self):
        with mock.patch("fetchers.article.requests.Session.get",
                        side_effect=requests.Timeout("timed out")):
            with self.assertRaises(article.RetryableError):
                article.fetch("https://example.com/doc")

    def test_connection_error_raises_retryable(self):
        with mock.patch("fetchers.article.requests.Session.get",
                        side_effect=requests.ConnectionError("refused")):
            with self.assertRaises(article.RetryableError):
                article.fetch("https://example.com/doc")

    def test_500_raises_retryable(self):
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp(status_code=500)):
            with self.assertRaises(article.RetryableError):
                article.fetch("https://example.com/doc")

    def test_502_raises_retryable(self):
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp(status_code=502)):
            with self.assertRaises(article.RetryableError):
                article.fetch("https://example.com/doc")

    def test_404_raises_fatal_permission(self):
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp(status_code=404)):
            with self.assertRaises(article.FatalPermissionError):
                article.fetch("https://example.com/doc")

    def test_403_raises_fatal_permission(self):
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp(status_code=403)):
            with self.assertRaises(article.FatalPermissionError):
                article.fetch("https://example.com/doc")

    def test_robots_disallow_raises_fatal_permission_before_any_get(self):
        self.mock_robots.return_value = False
        with mock.patch("fetchers.article.requests.Session.get") as m:
            with self.assertRaises(article.FatalPermissionError):
                article.fetch("https://example.com/doc")
            m.assert_not_called()

    def test_non_html_content_type_raises_fatal_content(self):
        with mock.patch("fetchers.article.requests.Session.get",
                        return_value=_resp(content_type="application/pdf")):
            with self.assertRaises(article.FatalContentError):
                article.fetch("https://example.com/doc")

    def test_blank_content_type_is_tolerated(self):
        with mock.patch("fetchers.article.requests.Session.get",
                        return_value=_resp(content_type="")):
            result = article.fetch("https://example.com/doc")
        self.assertIn("hello", result["html"])

    def test_empty_body_raises_fatal_content(self):
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp(text="")):
            with self.assertRaises(article.FatalContentError):
                article.fetch("https://example.com/doc")

    def test_whitespace_only_body_raises_fatal_content(self):
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp(text="   \n  ")):
            with self.assertRaises(article.FatalContentError):
                article.fetch("https://example.com/doc")

    def test_too_many_redirects_raises_fatal_content(self):
        with mock.patch("fetchers.article.requests.Session.get",
                        side_effect=requests.TooManyRedirects("redirect loop")):
            with self.assertRaises(article.FatalContentError):
                article.fetch("https://example.com/doc")

    def test_other_request_exception_raises_fatal_content(self):
        with mock.patch("fetchers.article.requests.Session.get",
                        side_effect=requests.exceptions.InvalidSchema("bad scheme")):
            with self.assertRaises(article.FatalContentError):
                article.fetch("ftp://example.com/doc")

    def test_js_hydrated_short_body_gets_warning(self):
        html = '<html><div id="__next"></div><body>short</body></html>'
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp(text=html)):
            result = article.fetch("https://example.com/doc")
        self.assertIn("likely_js_hydrated", result["warnings"])

    def test_js_hydrated_marker_but_long_body_no_warning(self):
        long_body = "word " * 500  # well over the 2000-char threshold
        html = f'<html><div id="__next"></div><body>{long_body}</body></html>'
        with mock.patch("fetchers.article.requests.Session.get", return_value=_resp(text=html)):
            result = article.fetch("https://example.com/doc")
        self.assertEqual(result["warnings"], [])

    def test_no_hydration_marker_no_warning_regardless_of_length(self):
        with mock.patch("fetchers.article.requests.Session.get",
                        return_value=_resp(text="<html><body>short</body></html>")):
            result = article.fetch("https://example.com/doc")
        self.assertEqual(result["warnings"], [])


class RobotsAllowsTests(unittest.TestCase):
    """_robots_allows itself, exercising the stdlib RobotFileParser's
    .parse() against real robots.txt text rather than mocking it away --
    this is the one piece of article.py worth testing against the real
    parser's behavior, since fail-open-on-error is the load-bearing
    property. Mocks urllib.request.urlopen (not RobotFileParser.read/
    can_fetch) since 2026-08-19's fix fetches robots.txt itself with an
    explicit request carrying USER_AGENT, rather than delegating the fetch
    to RobotFileParser.read()'s own bare urlopen()."""

    @staticmethod
    def _fake_response(body: bytes):
        cm = mock.MagicMock()
        cm.__enter__.return_value.read.return_value = body
        return cm

    def test_read_failure_fails_open(self):
        with mock.patch("urllib.request.urlopen",
                        side_effect=OSError("network unreachable")):
            self.assertTrue(article._robots_allows("https://example.com/doc"))

    def test_403_on_robots_txt_fails_disallow(self):
        """The one case that should NOT fail open: a 401/403 fetching
        robots.txt itself (with OUR real UA, not the bare urllib default)
        is a genuine access-denial signal, matching RobotFileParser.read()'s
        own convention for that status pair."""
        err = urllib.error.HTTPError("https://example.com/robots.txt", 403,
                                     "Forbidden", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            self.assertFalse(article._robots_allows("https://example.com/private"))

    def test_404_on_robots_txt_fails_open(self):
        """A 404 (no robots.txt at all) is the common case and must NOT be
        treated as disallow -- only 401/403 are."""
        err = urllib.error.HTTPError("https://example.com/robots.txt", 404,
                                     "Not Found", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            self.assertTrue(article._robots_allows("https://example.com/doc"))

    def test_disallow_rule_blocks(self):
        body = b"User-agent: *\nDisallow: /private\n"
        with mock.patch("urllib.request.urlopen", return_value=self._fake_response(body)):
            self.assertFalse(article._robots_allows("https://example.com/private"))

    def test_allow_rule_permits(self):
        body = b"User-agent: *\nDisallow: /private\n"
        with mock.patch("urllib.request.urlopen", return_value=self._fake_response(body)):
            self.assertTrue(article._robots_allows("https://example.com/doc"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
