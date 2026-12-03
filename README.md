Sync movies from [Trakt](https://trakt.tv/) to [Letterboxd](https://letterboxd.com/import/) using the Trakt API.

## Setup

1. Create an API app at <https://trakt.tv/oauth/applications> with redirect URI `http://localhost:8765/callback`.
2. Put its client ID in a `.env` file (gitignored; the app uses PKCE, so there is no secret):

   ```sh
   echo 'TRAKT_CLIENT_ID=...' > .env
   ```

   An exported `TRAKT_CLIENT_ID` overrides the file.

The first run opens a Trakt login page in your browser; approve it and the script picks up the login automatically.
The token is saved in `.trakt_token.json` and refreshed automatically.

## Usage

The first run needs a start date (inclusive):

```sh
./trakt_export.py --since 2024-12-08      # watched -> letterboxd_import.csv
./trakt_export.py --since 2024-04-04 -w   # watchlist -> letterboxd_watchlist.csv
```

Because `--since` is inclusive, the first run repeats the last item from the previous import; delete that row.

Later runs pick up where the last one stopped (saved in `.trakt_state.json`):

```sh
./trakt_export.py
./trakt_export.py -w
```

Each watch is its own row, so rewatches become separate diary entries.
Import the CSV at <https://letterboxd.com/import/>.

## Old backup files

`letterboxd.sh` converts the old Trakt VIP backup files.
Use the help to see what options are available.

```sh
./letterboxd.sh -h
```

## TODO

- Support multiple comments for the same movie?
