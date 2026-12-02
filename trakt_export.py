#!/usr/bin/env python3
"""Export new Trakt movie watches or watchlist adds to Letterboxd import CSVs."""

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
