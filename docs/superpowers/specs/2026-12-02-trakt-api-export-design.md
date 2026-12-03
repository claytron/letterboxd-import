# Trakt API export design

## Why

Trakt removed the backup export that `letterboxd.sh` reads.
A Python script pulls the same data from the Trakt API instead and writes the same Letterboxd import CSVs.
It remembers where the last run stopped, so future syncs need no date and produce no duplicates.

## Goals

- Export movie watches and watchlist adds newer than the last sync to the two existing CSV formats.
- First run catches up from watched 2024-12-08 (*Hot Frosty*) and watchlist 2024-04-04 (*The Luckiest Man in America*).
- Later runs need no arguments beyond `-w` for the watchlist.

## Non-goals

- Shows/episodes.
- Pushing to Letterboxd (import stays manual at <https://letterboxd.com/import/>).
- Third-party dependencies (stdlib only).

## Anti-goals

- Silently skipping items: a failed or partial run must never advance the saved sync point.

## Approaches (auth)

1. Paste code: originally chosen, but Trakt rejects the `urn:ietf:wg:oauth:2.0:oob` redirect URI.
   Smallest, no server.
2. **Local callback server (chosen):** script opens the browser and catches the code on `http://localhost:8765/callback`, checking a random `state`.
3. Device code flow: doesn't use the given authorize URL and unverified on the new auth host.

## Design

### Setup (one time)

1. Create an API app at <https://trakt.tv/oauth/applications> with redirect URI `http://localhost:8765/callback`.
2. Set `TRAKT_CLIENT_ID` (PKCE public client, no secret) in `.env` or the environment; the environment wins.

### Auth

- No token: open the authorize URL with a PKCE S256 `code_challenge` and random `state`, catch the redirect on `localhost:8765`, `POST https://api.trakt.tv/oauth/token` with `grant_type=authorization_code` and `code_verifier`.
- Token saved to `.trakt_token.json`.
- Expired token: refresh via the same endpoint with `grant_type=refresh_token`; if that fails, fall back to the browser login.

### CLI

```sh
./trakt_export.py --since 2024-12-08      # first run, watched -> letterboxd_import.csv
./trakt_export.py --since 2024-04-04 -w   # first run, watchlist -> letterboxd_watchlist.csv
./trakt_export.py                         # later runs
./trakt_export.py -w
```

- `--since DATE`: ISO date or datetime, inclusive; overrides saved state.
- `-w`: watchlist mode, as in `letterboxd.sh`.

### Sync state

- `.trakt_state.json` holds one timestamp per mode: `{"watched": "...", "watchlist": "..."}`.
- The value is the Trakt timestamp of the newest exported item (`watched_at` / `listed_at`), not the run time.
- From saved state the cutoff is exclusive (newer than the saved item); from `--since` it is inclusive.
- Written only after the CSV is fully written.
- No state and no `--since`: exit with a message.
- Nothing new: say so, write no CSV, leave state unchanged.
- First run repeats *Hot Frosty* and *The Luckiest Man in America*; delete those two rows by hand once.

### Data sources

All requests go to `https://api.trakt.tv` with `trakt-api-version: 2`, `trakt-api-key: $TRAKT_CLIENT_ID`, `Authorization: Bearer <token>`.
Paginate with `page`/`limit` until `X-Pagination-Page-Count`.

| Purpose | Endpoint | Date filter |
| --- | --- | --- |
| Watches | `GET /sync/history/movies?start_at=<cutoff>` | server side, plus client-side exclusive check |
| Ratings | `GET /sync/ratings/movies` | none, joined by Trakt ID |
| Reviews | `GET /users/me/comments/all/movies` | none, joined by Trakt ID |
| Watchlist | `GET /sync/watchlist/movies/added` | client side on `listed_at` |

Endpoint paths are from memory; the docs site couldn't be fetched (JS-rendered).
Verify on first real run.

### Output

`letterboxd_import.csv`: `imdbID,Title,Year,WatchedDate,Rating10,Review`

- One row per play, so rewatches become separate diary entries.
  This changes output from `letterboxd.sh`, which had one row per movie.
- `WatchedDate`: date part of `watched_at` in local time.
- `Rating10`: current rating on every row for that movie.

`letterboxd_watchlist.csv`: `imdbID,Title,Year,Review,ListedAt`

### Errors

- Non-2xx: print status and body, exit non-zero, write no CSV or state.
- `429`: sleep `Retry-After`, retry.
- Missing env vars: exit pointing to setup.

### Testing

- Assert-based self-check of the row builder (join, date trim, cutoff) on canned JSON.
- Manual first run against the real account; check first/last rows against Trakt.

## Builder's calls (made by Claude, correct if wrong)

- A movie's review goes only on its most recent watch row, so Letterboxd doesn't get duplicate reviews; with several reviews, the newest wins.
- `letterboxd.sh` stays for old backups; delete later if unused.
- `.trakt_token.json` and `.trakt_state.json` added to `.gitignore`.
