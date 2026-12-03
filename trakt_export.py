#!/usr/bin/env python3
"""Export new Trakt movie watches or watchlist adds to Letterboxd import CSVs."""

import argparse
import base64
import csv
import hashlib
import http.server
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timezone

API = "https://api.trakt.tv"
AUTHORIZE = "https://auth.trakt.tv/oauth/authorize"
CALLBACK_PORT = 8765
REDIRECT = f"http://localhost:{CALLBACK_PORT}/callback"
USER_AGENT = "letterboxd-import/1.0"
SPEC = "docs/superpowers/specs/2026-12-02-trakt-api-export-design.md"


def parse_ts(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def movie_cols(movie):
    return [movie["ids"].get("imdb") or "", movie["title"], movie["year"]]


def watched_rows(history, ratings, comments, tz=None):
    rating = {r["movie"]["ids"]["trakt"]: r["rating"] for r in ratings}
    review = {}
    for c in sorted(comments, key=lambda c: c["comment"]["created_at"]):
        review[c["movie"]["ids"]["trakt"]] = c["comment"]["comment"]
    rows = []
    for h in history:
        trakt_id = h["movie"]["ids"]["trakt"]
        date = parse_ts(h["watched_at"]).astimezone(tz).date().isoformat()
        # History is newest first, so pop puts the review on the latest watch only.
        rows.append(movie_cols(h["movie"]) + [date, rating.get(trakt_id, ""), review.pop(trakt_id, "")])
    return rows


def watchlist_rows(items):
    return [movie_cols(i["movie"]) + [i.get("notes") or "", i["listed_at"]] for i in items]


def load_state(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def save_state(path, state):
    with open(path, "w") as f:
        json.dump(state, f, indent=2)


def resolve_cutoff(mode, since, state):
    """Return (cutoff, inclusive): --since is inclusive, the saved item is exclusive."""
    if since:
        return datetime.fromisoformat(since).astimezone(), True  # naive -> local time
    if mode in state:
        return parse_ts(state[mode]), False
    sys.exit(f"No saved sync point for {mode}; pass --since DATE")


def is_new(ts, cutoff, inclusive):
    t = parse_ts(ts)
    return t >= cutoff if inclusive else t > cutoff


def load_dotenv(path=".env"):
    """Set KEY=value lines from path into os.environ; real environment variables win."""
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.removeprefix("export ").split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def client():
    cid = os.environ.get("TRAKT_CLIENT_ID")
    if not cid:
        sys.exit(f"Set TRAKT_CLIENT_ID in .env or the environment; see {SPEC}")
    return cid


def pkce_pair():
    """Return (code_verifier, S256 code_challenge) for a public OAuth client."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize_url(cid, challenge, state):
    query = urllib.parse.urlencode({"response_type": "code", "client_id": cid, "redirect_uri": REDIRECT,
                                    "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    return f"{AUTHORIZE}?{query}"


def parse_callback(path, state):
    """Return the auth code from the redirect path; exit on a forged (state mismatch) or denied login."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
    if q.get("state") != [state]:
        sys.exit("Login callback state mismatch; run again")
    if "code" not in q:
        sys.exit(f"Login failed: {q.get('error', ['no code returned'])[0]}")
    return q["code"][0]


def wait_for_callback():
    """Serve localhost until the browser hits /callback; return that request path."""
    hit = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if not self.path.startswith("/callback"):  # e.g. /favicon.ico
                self.send_response(404)
                self.end_headers()
                return
            hit["path"] = self.path
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Trakt login received; you can close this tab.")

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", CALLBACK_PORT), Handler) as server:
        while "path" not in hit:
            server.handle_request()
    return hit["path"]


def request(req, opener=urllib.request.urlopen):
    """Open req, retrying on 429; exit on any other HTTP error. Returns (body, headers)."""
    while True:
        try:
            with opener(req) as resp:
                return json.load(resp), resp.headers
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", "1")))
                continue
            sys.exit(f"{req.full_url}: HTTP {e.code}\n{e.read().decode(errors='replace')}")


def api_get(path, token, params=None, opener=urllib.request.urlopen):
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "trakt-api-version": "2",
        "trakt-api-key": os.environ["TRAKT_CLIENT_ID"],
        "Authorization": f"Bearer {token}",
    }
    items, page = [], 1
    while True:
        query = urllib.parse.urlencode({**(params or {}), "page": page, "limit": 100})
        body, resp_headers = request(urllib.request.Request(f"{API}{path}?{query}", headers=headers), opener)
        items += body
        if page >= int(resp_headers.get("X-Pagination-Page-Count") or 1):
            return items
        page += 1


def post_token(data):
    req = urllib.request.Request(f"{API}/oauth/token", data=json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    return request(req)[0]


def get_token(path=".trakt_token.json"):
    cid = client()
    base = {"client_id": cid, "redirect_uri": REDIRECT}
    token = load_state(path)
    if token and time.time() < token["created_at"] + token["expires_in"]:
        return token["access_token"]
    if token:
        try:
            token = post_token({**base, "grant_type": "refresh_token", "refresh_token": token["refresh_token"]})
        except SystemExit as e:
            print(f"Token refresh failed, logging in again: {e}", file=sys.stderr)
            token = None
    if not token:
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(16)
        url = authorize_url(cid, challenge, state)
        print(f"Approve access in your browser (opening it now):\n{url}")
        webbrowser.open(url)
        code = parse_callback(wait_for_callback(), state)
        token = post_token({**base, "grant_type": "authorization_code", "code": code, "code_verifier": verifier})
    save_state(path, token)
    os.chmod(path, 0o600)  # holds login credentials
    return token["access_token"]


MODES = {
    "watched": ("letterboxd_import.csv", "watched_at", ["imdbID", "Title", "Year", "WatchedDate", "Rating10", "Review"]),
    "watchlist": ("letterboxd_watchlist.csv", "listed_at", ["imdbID", "Title", "Year", "Review", "ListedAt"]),
}


def run(mode, since, fetch, state_path, out_path):
    """Export items newer than the cutoff to out_path; advance the saved state only after the CSV is written."""
    _, ts_field, header = MODES[mode]
    state = load_state(state_path)
    cutoff, inclusive = resolve_cutoff(mode, since, state)
    if mode == "watched":
        start_at = cutoff.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        items = fetch("/sync/history/movies", {"start_at": start_at})
    else:
        items = fetch("/sync/watchlist/movies/added")
    items = [i for i in items if is_new(i[ts_field], cutoff, inclusive)]
    if not items:
        print(f"No new {mode} items")
        return 0
    if mode == "watched":
        # Reviews from before the cutoff were already imported; don't repost them on a rewatch.
        comments = [c for c in fetch("/users/me/comments/all/movies")
                    if is_new(c["comment"]["created_at"], cutoff, inclusive)]
        rows = watched_rows(items, fetch("/sync/ratings/movies"), comments)
    else:
        rows = watchlist_rows(items)
    with open(out_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
    state[mode] = max(items, key=lambda i: parse_ts(i[ts_field]))[ts_field]
    save_state(state_path, state)
    print(f"{out_path} created ({len(rows)} rows)")
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", help="ISO date or datetime (inclusive); overrides the saved sync point")
    parser.add_argument("-w", action="store_true", help="export the watchlist instead of watched movies")
    args = parser.parse_args()
    mode = "watchlist" if args.w else "watched"
    load_dotenv()
    token = get_token()
    run(mode, args.since, lambda path, params=None: api_get(path, token, params), ".trakt_state.json", MODES[mode][0])


if __name__ == "__main__":
    main()
