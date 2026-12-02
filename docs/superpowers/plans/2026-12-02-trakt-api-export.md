# Trakt API Export Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A stdlib-only Python script that pulls new Trakt movie watches or watchlist adds since the last sync and writes the existing Letterboxd import CSVs.

**Architecture:** One script, `trakt_export.py`, with pure functions (row building, cutoff, state) separated from I/O (HTTP, auth, file writes) so the pure parts are unit-tested and `run()` takes an injected fetch function.
Tests live in `test_trakt_export.py`, run with `python3 -m unittest`.

**Tech Stack:** Python 3 stdlib (`urllib.request`, `json`, `csv`, `argparse`, `datetime`, `unittest`).

**Spec:** `docs/superpowers/specs/2026-12-02-trakt-api-export-design.md`

## Global Constraints

- Stdlib only; no `requirements.txt`.
- API base `https://api.trakt.tv`; authorize URL `https://auth.trakt.tv/oauth/authorize`; redirect URI `urn:ietf:wg:oauth:2.0:oob`.
- Headers on every API call: `trakt-api-version: 2`, `trakt-api-key: $TRAKT_CLIENT_ID`, `Authorization: Bearer <token>`, `Content-Type: application/json`.
- Env vars: `TRAKT_CLIENT_ID`, `TRAKT_CLIENT_SECRET`.
- Files: `.trakt_token.json`, `.trakt_state.json`, `letterboxd_import.csv`, `letterboxd_watchlist.csv` in the current directory.
- Watched CSV header: `imdbID,Title,Year,WatchedDate,Rating10,Review`.
- Watchlist CSV header: `imdbID,Title,Year,Review,ListedAt`.
- State keys: `watched`, `watchlist`; value is the Trakt timestamp string of the newest exported item.
- `--since` cutoff is inclusive; saved-state cutoff is exclusive.
- State is written only after the CSV is fully written; never on error or empty result.

## Review Focus

- Movie with `ids.imdb` = `null`: row still written with empty `imdbID` (Letterboxd matches on title/year).
  Test in Task 1.
- `watched_at` near UTC midnight: `WatchedDate` uses local date, not the UTC date.
  Test in Task 1.
- Item whose timestamp equals the saved state: excluded (no duplicate on the next run).
  Test in Task 2.
- Review text with commas, quotes, newlines: CSV stays valid.
  Test in Task 4.
- Fetch fails midway: no CSV, state unchanged.
  Test in Task 4.

---

### Task 1: Row builders

**Files:**

- Create: `trakt_export.py`
- Test: `test_trakt_export.py`

**Interfaces:**

- Produces:
  - `watched_rows(history: list[dict], ratings: list[dict], comments: list[dict], tz=None) -> list[list]` — one row per history item in input order; `tz=None` means local time.
  - `watchlist_rows(items: list[dict]) -> list[list]`.
  - Input shapes (Trakt): history item `{"watched_at", "movie": {"title", "year", "ids": {"trakt", "imdb"}}}`; rating `{"rating", "movie": {...}}`; comment `{"comment": {"comment", "created_at"}, "movie": {...}}`; watchlist item `{"listed_at", "notes", "movie": {...}}`.

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run to verify failure**

Run: `python3 -m unittest test_trakt_export -v` Expected: FAIL / ImportError on `watched_rows`.

- [ ] **Step 3: Implement `watched_rows` and `watchlist_rows` in `trakt_export.py`**

Index ratings and comments by `movie.ids.trakt`; for comments keep the one with max `created_at`.
Attach the review only to the first row seen per movie (history is newest first).
Parse timestamps with `datetime.fromisoformat(ts.replace("Z", "+00:00"))`, then `.astimezone(tz)`.
`None` values become `""`.

- [ ] **Step 4: Run to verify pass**

Run: `python3 -m unittest test_trakt_export -v` Expected: 4 tests OK.

- [ ] **Step 5: Commit**

```bash
git add trakt_export.py test_trakt_export.py
git commit -m "feat: build Letterboxd rows from Trakt data"
```

### Task 2: Cutoff and sync state

**Files:**

- Modify: `trakt_export.py`
- Test: `test_trakt_export.py`

**Interfaces:**

- Produces:
  - `load_state(path: str) -> dict` — `{}` if the file is missing.
  - `save_state(path: str, state: dict) -> None` — writes JSON.
  - `resolve_cutoff(mode: str, since: str | None, state: dict) -> tuple[datetime, bool]` — `(cutoff, inclusive)`; `since` wins (inclusive, date-only means local midnight); else `state[mode]` (exclusive); else `sys.exit("No saved sync point for <mode>; pass --since DATE")`.
  - `is_new(ts: str, cutoff: datetime, inclusive: bool) -> bool`.

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run to verify failure**

Run: `python3 -m unittest test_trakt_export -v` Expected: new tests FAIL with ImportError.

- [ ] **Step 3: Implement the four functions in `trakt_export.py`**

- [ ] **Step 4: Run to verify pass**

Run: `python3 -m unittest test_trakt_export -v` Expected: 8 tests OK.

- [ ] **Step 5: Commit**

```bash
git add trakt_export.py test_trakt_export.py
git commit -m "feat: resolve sync cutoff from --since or saved state"
```

### Task 3: Trakt HTTP client and auth

**Files:**

- Modify: `trakt_export.py`, `.gitignore`
- Test: `test_trakt_export.py`

**Interfaces:**

- Produces:
  - `api_get(path: str, token: str, params: dict | None = None, opener=urllib.request.urlopen) -> list` — follows `page`/`limit=100` until `X-Pagination-Page-Count`; no header means single page; on HTTP 429 sleeps `Retry-After` seconds and retries; other errors print status + body and `sys.exit(1)`.
  - `get_token(path: str = ".trakt_token.json") -> str` — loads token; if `created_at + expires_in` has passed, refreshes via `POST https://api.trakt.tv/oauth/token` with `grant_type=refresh_token`; if no token or refresh fails, prints the authorize URL (`response_type=code`, `client_id`, `redirect_uri`), reads the code with `input("Paste code: ")`, posts `grant_type=authorization_code`; saves the response JSON.
  - Missing env vars: `sys.exit("Set TRAKT_CLIENT_ID and TRAKT_CLIENT_SECRET; see docs/superpowers/specs/2026-12-02-trakt-api-export-design.md")`.

- [ ] **Step 1: Write the failing pagination test**

```python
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
```

- [ ] **Step 2: Run to verify failure**

Run: `python3 -m unittest test_trakt_export -v` Expected: FAIL with ImportError on `api_get`.

- [ ] **Step 3: Implement `api_get` and `get_token`; append `.trakt_token.json` and `.trakt_state.json` to `.gitignore`**

- [ ] **Step 4: Run to verify pass**

Run: `python3 -m unittest test_trakt_export -v` Expected: 9 tests OK.

- [ ] **Step 5: Commit**

```bash
git add trakt_export.py test_trakt_export.py .gitignore
git commit -m "feat: Trakt API client with paste-code OAuth"
```

### Task 4: `run()` and CLI

**Files:**

- Modify: `trakt_export.py`, `README.md`
- Test: `test_trakt_export.py`

**Interfaces:**

- Consumes: everything above.
- Produces:
  - `run(mode: str, since: str | None, fetch, state_path: str, out_path: str) -> int` — `fetch(path, params=None) -> list`; returns rows written.
    - `watched`: `fetch("/sync/history/movies", {"start_at": cutoff ISO in UTC})`, `fetch("/sync/ratings/movies")`, `fetch("/users/me/comments/all/movies")`; keep history items where `is_new(watched_at, ...)`.
    - `watchlist`: `fetch("/sync/watchlist/movies/added")`; keep where `is_new(listed_at, ...)`.
    - Nothing new: print `No new <mode> items`, return 0, touch no files.
    - Else write header + rows with `csv.writer` (`newline=""`), then `save_state` with the max timestamp, print `<out_path> created (<n> rows)`.
  - `main()` — `argparse`: `--since`, `-w`; builds `fetch` from `get_token()` + `api_get`; output path per mode from Global Constraints.
  - Script has `#!/usr/bin/env python3` and is `chmod +x`.
- [ ] **Step 1: Write the failing tests**

```python
class RunTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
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

    def test_nothing_new_touches_nothing(self):
        save_state(self.state, {"watchlist": "2025-03-01T10:00:00.000Z"})
        items = [{"listed_at": "2025-03-01T10:00:00.000Z", "notes": None, "movie": self.movie}]
        self.assertEqual(run("watchlist", None, lambda p, params=None: items, self.state, self.out), 0)
        self.assertFalse(os.path.exists(self.out))
```

- [ ] **Step 2: Run to verify failure**

Run: `python3 -m unittest test_trakt_export -v` Expected: FAIL with ImportError on `run`.

- [ ] **Step 3: Implement `run()` and `main()`; `chmod +x trakt_export.py`**

- [ ] **Step 4: Run to verify pass**

Run: `python3 -m unittest test_trakt_export -v` Expected: 12 tests OK.

- [ ] **Step 5: Update `README.md`**

Lead with the API script: setup (create app with redirect URI `urn:ietf:wg:oauth:2.0:oob`, export the two env vars), first-run commands from the spec's CLI section, later runs, and the note to delete the repeated first row on the first run.
Keep the `letterboxd.sh` section below as "Old backup files".
Remove the TODO "Separate entry for each watch?".
One sentence per line; run `rumdl check --fix README.md`.

- [ ] **Step 6: Commit**

```bash
git add trakt_export.py test_trakt_export.py README.md
git commit -m "feat: trakt_export CLI with saved sync point"
```

### Task 5: First real run (manual, with the user)

- [ ] **Step 1:** User runs `./trakt_export.py --since 2024-12-08` and completes the paste-code login.
  Expected: `letterboxd_import.csv created (N rows)`; first data row is newest watch, last is *Hot Frosty*.
  If any endpoint 404s, fix the path in `run()` and note it in the spec.
- [ ] **Step 2:** User runs `./trakt_export.py --since 2024-04-04 -w`.
  Expected: `letterboxd_watchlist.csv` with *The Luckiest Man in America* among the rows.
- [ ] **Step 3:** Rerun both without `--since`.
  Expected: `No new watched items` / `No new watchlist items`.
