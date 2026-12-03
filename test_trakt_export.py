import base64
import contextlib
import hashlib
import csv
import io
import json
import os
import tempfile
import unittest
import unittest.mock
import urllib.parse
from datetime import timedelta, timezone

from trakt_export import api_get, load_dotenv, authorize_url, parse_callback, pkce_pair, is_new, load_state, resolve_cutoff, run, save_state, watched_rows, watchlist_rows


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


class DotenvTests(unittest.TestCase):
    def test_load_dotenv_sets_missing_vars_only(self):
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.dict(os.environ, {"KEEP": "shell"}, clear=True):
            p = os.path.join(d, ".env")
            with open(p, "w") as f:
                f.write('# comment\n\nTRAKT_CLIENT_ID="abc123"\nexport OTHER=x\nKEEP=file\n')
            load_dotenv(p)
            self.assertEqual(os.environ["TRAKT_CLIENT_ID"], "abc123")
            self.assertEqual(os.environ["OTHER"], "x")
            self.assertEqual(os.environ["KEEP"], "shell")

    def test_load_dotenv_missing_file_is_fine(self):
        load_dotenv("/nonexistent/.env")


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
    def test_pkce_pair(self):
        verifier, challenge = pkce_pair()
        self.assertTrue(43 <= len(verifier) <= 128)
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(challenge, digest)

    def test_authorize_url_sends_s256_challenge(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(authorize_url("cid", "chal", "st")).query)
        self.assertEqual(q["code_challenge"], ["chal"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["client_id"], ["cid"])
        self.assertEqual(q["state"], ["st"])
        self.assertEqual(q["redirect_uri"], ["http://localhost:8765/callback"])

    def test_parse_callback_returns_code(self):
        self.assertEqual(parse_callback("/callback?code=abc&state=st", "st"), "abc")

    def test_parse_callback_rejects_wrong_state(self):
        with self.assertRaises(SystemExit):
            parse_callback("/callback?code=abc&state=evil", "st")

    def test_parse_callback_reports_denied_login(self):
        with self.assertRaises(SystemExit):
            parse_callback("/callback?error=access_denied&state=st", "st")

    def test_api_get_paginates(self):
        pages = {1: [{"a": 1}], 2: [{"a": 2}]}

        def opener(req):
            page = int(urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)["page"][0])
            resp = io.BytesIO(json.dumps(pages[page]).encode())
            self.assertTrue(req.get_header("User-agent"))
            resp.headers = {"X-Pagination-Page-Count": "2"}
            return contextlib.nullcontext(resp)
        os.environ.setdefault("TRAKT_CLIENT_ID", "id")
        self.assertEqual(api_get("/sync/history/movies", "tok", opener=opener), [{"a": 1}, {"a": 2}])


class RunTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = os.path.join(self.dir.name, "state.json")
        self.out = os.path.join(self.dir.name, "out.csv")
        self.movie = {"title": "A, \"B\"\nC", "year": 2025, "ids": {"trakt": 1, "imdb": "tt1"}}

    def test_writes_csv_and_state(self):
        items = [{"listed_at": "2025-03-01T10:00:00.000Z", "notes": "x, \"y\"\nz", "movie": self.movie}]
        n = run("watchlist", "2024-04-04", lambda p, params=None: items, self.state, self.out)
        self.assertEqual(n, 1)
        with open(self.out, newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], ["imdbID", "Title", "Year", "Review", "ListedAt"])
        self.assertEqual(rows[1][1], "A, \"B\"\nC")
        self.assertEqual(rows[1][3], "x, \"y\"\nz")
        self.assertEqual(load_state(self.state), {"watchlist": "2025-03-01T10:00:00.000Z"})

    def test_fetch_failure_leaves_no_files(self):
        def boom(p, params=None):
            raise SystemExit(1)
        with self.assertRaises(SystemExit):
            run("watched", "2024-12-08", boom, self.state, self.out)
        self.assertFalse(os.path.exists(self.out))
        self.assertFalse(os.path.exists(self.state))

    def watched_fetch(self, comments):
        def fetch(path, params=None):
            return {
                "/sync/history/movies": [{"watched_at": "2025-01-02T20:00:00.000Z", "movie": self.movie}],
                "/sync/ratings/movies": [{"rating": 8, "movie": self.movie}],
                "/users/me/comments/all/movies": comments,
            }[path]
        return fetch

    def test_watched_uses_comments_endpoint(self):
        comments = [{"comment": {"comment": "great", "created_at": "2025-01-03T00:00:00.000Z"}, "movie": self.movie}]
        run("watched", "2024-12-08", self.watched_fetch(comments), self.state, self.out)
        with open(self.out, newline="") as f:
            self.assertEqual(list(csv.reader(f))[1][4:], ["8", "great"])

    def test_watched_skips_reviews_older_than_cutoff(self):
        comments = [{"comment": {"comment": "old", "created_at": "2023-01-01T00:00:00.000Z"}, "movie": self.movie}]
        run("watched", "2024-12-08", self.watched_fetch(comments), self.state, self.out)
        with open(self.out, newline="") as f:
            self.assertEqual(list(csv.reader(f))[1][5], "")

    def test_nothing_new_touches_nothing(self):
        save_state(self.state, {"watchlist": "2025-03-01T10:00:00.000Z"})
        items = [{"listed_at": "2025-03-01T10:00:00.000Z", "notes": None, "movie": self.movie}]
        self.assertEqual(run("watchlist", None, lambda p, params=None: items, self.state, self.out), 0)
        self.assertFalse(os.path.exists(self.out))


if __name__ == "__main__":
    unittest.main()
