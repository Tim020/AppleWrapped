#!/bin/sh
# Builds and runs itlib_compare in a private temp dir, then deletes the dump.
# Run from Terminal with Music open. Prints only booleans and percentages.
set -eu
src=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
umask 077
swiftc -o "$tmp/itlib_compare" "$src/itlib_compare.swift"
codesign -s - -f "$tmp/itlib_compare"
osascript -l JavaScript "$src/dump_scripting.js" > "$tmp/dump.json"
"$tmp/itlib_compare" "$tmp/dump.json"
