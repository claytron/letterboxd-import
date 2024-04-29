#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat << EOF
usage: $0 -b base_path

OPTIONS:
   -b  The base path to the Trakt backup files
   -d  Turn on debugging output
   -h  Show this message
EOF
}

# Initialize options
base_path=

while getopts "hdb:" OPTION
do
    case $OPTION in
        b)
            base_path=$OPTARG
            ;;
        d)
            set -x
            ;;
        h)
            usage
            exit 0
            ;;
        ?)
            usage
            exit 1
            ;;
    esac
done

if [ -z "$base_path" ]; then
    usage

    echo
    echo Error: base path is required
    exit 1
fi

read -d '' -r letterboxd_query <<'EOF' || true
# Combine the ratings and watched data by the Trakt ID
JOIN(
  ($ratings[] | INDEX(.movie.ids.trakt | tostring));
  .[];
  .movie.ids.trakt | tostring;
  add
)
| JOIN(
  ($comments[] | INDEX(.movie.ids.trakt | tostring));
  .;
  .movie.ids.trakt | tostring;
  add
)
# Remove the time information from the watched date
| .last_watched_at |= sub( "T.*"; "")
# Create our CSV output
| .last_watched_at as $WatchedDate | .movie.ids.imdb as $imdbID | .rating as $Rating10 | .movie.title as $Title | .movie.year as $Year | .comment.comment as $Review | .last_updated_at as $LastUpdated
| [$imdbID, $Title, $Year, $WatchedDate, $LastUpdated, $Rating10, $Review]
| @csv
EOF

# Create the CSV header
echo "imdbID,Title,Year,WatchedDate,LastUpdated,Rating10,Review" > letterboxd.csv

# Combine the ratings and watched movies JSON files and generate the CSV
jq -r --slurpfile ratings "${base_path}/ratings/ratings-movies.json" --slurpfile comments "${base_path}/comments/comments-movies.json" "$letterboxd_query" "${base_path}/watched/watched-movies.json" >> letterboxd.csv

echo "letterboxd.csv created"