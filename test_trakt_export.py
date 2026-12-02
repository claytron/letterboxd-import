import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.parse
from datetime import timedelta, timezone

from trakt_export import api_get, is_new, load_state, resolve_cutoff, save_state, watched_rows, watchlist_rows


class RowTests(unittest.TestCase):
    def movie(self, trakt=1, imdb="tt1"):
        return {"title": "Hot Frosty", "year": 2024, "ids": {"trakt": trakt, "imdb": imdb}}

    def test_watched_joins_rating_and_review_on_latest_watch_only(self):
        history = [  # Trakt returns newest first
            {"watched_at": "2025-01-02T20:00:00.000Z", "movie": self.movie()},
            {"watched_at": "2024-12-20T20:00:00.000Z", "movie": self.movie()},
        ]
        ratings = [{"rating": 7, "movie": self.movie()}]
        comments = [
            {"comment": {"comment": "old", "created_at": "2024-12-21T00:00:00.000Z"}, "movie": self.movie()},
            {"comment": {"comment": "new", "created_at": "2025-01-03T00:00:00.000Z"}, "movie": self.movie()},
        ]
        rows = watched_rows(history, ratings, comments, tz=timezone.utc)
        self.assertEqual(rows, [
            ["tt1", "Hot Frosty", 2024, "2025-01-02", 7, "new"],
            ["tt1", "Hot Frosty", 2024, "2024-12-20", 7, ""],
        ])

    def test_watched_date_is_local(self):
        history = [{"watched_at": "2025-01-02T03:00:00.000Z", "movie": self.movie()}]
        est = timezone(timedelta(hours=-5))
        self.assertEqual(watched_rows(history, [], [], tz=est)[0][3], "2025-01-01")

    def test_missing_imdb_and_rating(self):
        history = [{"watched_at": "2025-01-02T20:00:00.000Z", "movie": self.movie(imdb=None)}]
        self.assertEqual(watched_rows(history, [], [], tz=timezone.utc),
                         [["", "Hot Frosty", 2024, "2025-01-02", "", ""]])

    def test_watchlist_rows(self):
        items = [{"listed_at": "2025-03-01T10:00:00.000Z", "notes": None, "movie": self.movie()}]
        self.assertEqual(watchlist_rows(items),
                         [["tt1", "Hot Frosty", 2024, "", "2025-03-01T10:00:00.000Z"]])


class CutoffTests(unittest.TestCase):
    def test_since_overrides_state_and_is_inclusive(self):
        cutoff, inclusive = resolve_cutoff("watched", "2024-12-08", {"watched": "2025-01-01T00:00:00.000Z"})
        self.assertTrue(inclusive)
        self.assertEqual(cutoff.date().isoformat(), "2024-12-08")

    def test_state_is_exclusive(self):
        ts = "2025-01-02T20:00:00.000Z"
        cutoff, inclusive = resolve_cutoff("watched", None, {"watched": ts})
        self.assertFalse(is_new(ts, cutoff, inclusive))
        self.assertTrue(is_new("2025-01-02T20:00:01.000Z", cutoff, inclusive))

    def test_no_state_no_since_exits(self):
        with self.assertRaises(SystemExit):
            resolve_cutoff("watchlist", None, {})

    def test_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            self.assertEqual(load_state(p), {})
            save_state(p, {"watched": "x"})
            self.assertEqual(load_state(p), {"watched": "x"})


class ApiTests(unittest.TestCase):
    def test_api_get_paginates(self):
        pages = {1: [{"a": 1}], 2: [{"a": 2}]}

        def opener(req):
            page = int(urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)["page"][0])
            resp = io.BytesIO(json.dumps(pages[page]).encode())
            resp.headers = {"X-Pagination-Page-Count": "2"}
            return contextlib.nullcontext(resp)
        os.environ.setdefault("TRAKT_CLIENT_ID", "id")
        self.assertEqual(api_get("/sync/history/movies", "tok", opener=opener), [{"a": 1}, {"a": 2}])


if __name__ == "__main__":
    unittest.main()
