#!/usr/bin/env python3
"""Export new Trakt movie watches or watchlist adds to Letterboxd import CSVs."""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

API = "https://api.trakt.tv"
AUTHORIZE = "https://auth.trakt.tv/oauth/authorize"
REDIRECT = "urn:ietf:wg:oauth:2.0:oob"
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


def client():
    cid, secret = os.environ.get("TRAKT_CLIENT_ID"), os.environ.get("TRAKT_CLIENT_SECRET")
    if not cid or not secret:
        sys.exit(f"Set TRAKT_CLIENT_ID and TRAKT_CLIENT_SECRET; see {SPEC}")
    return cid, secret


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
                                 headers={"Content-Type": "application/json"})
    return request(req)[0]


def get_token(path=".trakt_token.json"):
    cid, secret = client()
    base = {"client_id": cid, "client_secret": secret, "redirect_uri": REDIRECT}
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
        query = urllib.parse.urlencode({"response_type": "code", "client_id": cid, "redirect_uri": REDIRECT})
        print(f"Open this URL, approve, and paste the code:\n{AUTHORIZE}?{query}")
        code = input("Paste code: ").strip()
        token = post_token({**base, "grant_type": "authorization_code", "code": code})
    save_state(path, token)
    os.chmod(path, 0o600)  # holds login credentials
    return token["access_token"]
