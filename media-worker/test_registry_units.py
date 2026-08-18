#!/usr/bin/env python3
"""Pure-function regression tests for media-worker/fetchers/ and
media-worker/extractors/ (IV2-0-3). No network, model inference, or
database access -- run directly: python3 /app/test_registry_units.py

Uses isolated registry dicts per test (never the real global _FETCHERS,
which server.py populates with a real "youtube_video" entry at import time)
so these tests cannot leak state into, or be affected by, that registration.
"""
import unittest

import extractors
import fetchers


class FetcherRegistryTests(unittest.TestCase):
    def setUp(self):
        self._orig = dict(fetchers._FETCHERS)
        fetchers._FETCHERS.clear()

    def tearDown(self):
        fetchers._FETCHERS.clear()
        fetchers._FETCHERS.update(self._orig)

    def test_register_and_get(self):
        f = fetchers.Fetcher(resolve_meta=lambda u: {}, acquire=lambda *a: {})
        fetchers.register("test_type", f)
        self.assertIs(fetchers.get("test_type"), f)

    def test_get_unregistered_returns_none(self):
        self.assertIsNone(fetchers.get("nothing_here"))

    def test_registered_types_sorted(self):
        fetchers.register("zzz", fetchers.Fetcher(lambda u: {}, lambda *a: {}))
        fetchers.register("aaa", fetchers.Fetcher(lambda u: {}, lambda *a: {}))
        self.assertEqual(fetchers.registered_types(), ["aaa", "zzz"])

    def test_fetcher_holds_both_phases(self):
        resolve = lambda u: {"x": 1}
        acquire = lambda *a: {"y": 2}
        f = fetchers.Fetcher(resolve, acquire)
        self.assertIs(f.resolve_meta, resolve)
        self.assertIs(f.acquire, acquire)


class ExtractorRegistryTests(unittest.TestCase):
    def setUp(self):
        self._orig = dict(extractors._EXTRACTORS)
        extractors._EXTRACTORS.clear()

    def tearDown(self):
        extractors._EXTRACTORS.clear()
        extractors._EXTRACTORS.update(self._orig)

    def test_register_and_get(self):
        e = extractors.Extractor(extract=lambda raw: [])
        extractors.register("test_type", e)
        self.assertIs(extractors.get("test_type"), e)

    def test_get_unregistered_returns_none(self):
        self.assertIsNone(extractors.get("nothing_here"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
