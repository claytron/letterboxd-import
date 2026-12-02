#!/usr/bin/env python3
"""Export new Trakt movie watches or watchlist adds to Letterboxd import CSVs."""

import json
import os
import sys
from datetime import datetime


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
