// Read-only bulk read of the Music library via Apple Events (JXA).
// Usage: osascript -l JavaScript dump_scripting.js > <private temp file>
// The output contains real library data. Never commit it; delete it after use.
function run() {
  const t = Application('Music').libraryPlaylists[0].tracks;
  const epoch = d => d ? d.getTime() / 1000 : null;
  return JSON.stringify({
    id: t.persistentID(),
    plays: t.playedCount(),
    skips: t.skippedCount(),
    played: t.playedDate().map(epoch),
  });
}
