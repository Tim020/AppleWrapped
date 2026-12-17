#!/bin/sh
# Polls Music for one track's play count and last played date. Read-only.
# Usage: watch_track.sh <16-hex persistent ID> [interval seconds] [polls]
# Output is personal listening data: keep it local.
set -eu
id=${1:?usage: watch_track.sh <persistent ID> [interval] [polls]}
printf '%s' "$id" | grep -Eqx '[0-9A-F]{16}' || { echo "not a persistent ID" >&2; exit 2; }
interval=${2:-300}
polls=${3:-288}
i=0
while [ "$i" -lt "$polls" ]; do
  if pgrep -xq Music; then
    value=$(osascript -e "tell application \"Music\" to tell (first track of library playlist 1 whose persistent ID is \"$id\") to get {played count, played date}")
  else
    value="Music not running (not launched by this script)"
  fi
  echo "$(date '+%F %T')  $value"
  i=$((i + 1))
  if [ "$i" -lt "$polls" ]; then sleep "$interval"; fi
done
