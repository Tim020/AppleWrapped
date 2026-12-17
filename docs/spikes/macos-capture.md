# Spike: better native ways to capture listening data on macOS (issue #11)

## Recommendation

1. **Keep the scheduled bulk AppleScript/JXA scan as the source of truth.** It works here, reads each
   property for the whole library in one call, and supplies the persistent ID and counts.
2. **Later, optionally add a small listener** for more exact play times. Prefer the documented library
   change notification (re-query recently played tracks when it fires) if manual test 1 shows it fires
   on play count changes. Otherwise use the undocumented `playerInfo`. Either is enrichment only:
   events sent while the listener is not running are lost.
3. **Do not move to `iTunesLibrary.framework` yet.** It needs a separate Media Library permission, which
   was denied here, so its freshness is untested. Revisit after manual test 3.
4. **Do not use MusicKit / Apple Music API for counting.** The documented recently-played endpoint
   shows no play timestamps or counts and needs developer and user tokens.
5. **Other devices: unknown.** Design ingestion so counts may arrive late and jump by more than one.
   Run manual test 4.

Tested on macOS 26.7.3 (Apple silicon), Swift 6.4.4, December 2026. All probes are read-only.

### Notes for the scan being built in parallel

- **Verified:** AppleScript persistent IDs here were all unique, 16-character upper-case hex, and some
  have the top bit set. Keep them as strings; they do not all fit in a signed 64-bit integer.
- **Verified:** bulk JXA reads (`tracks.persistentID()`, `.playedCount()`, ...) work. See
  [`dump_scripting.js`](probes/dump_scripting.js).
- **Unverified (inference):** separate bulk reads are not one atomic snapshot. If the library changes
  between calls, the arrays could misalign. Re-read the ID array afterwards and retry if it differs.
- **Unverified (inference):** use `played_date`, not the scan time, to date a play.

## 1. `com.apple.Music.playerInfo` distributed notification

**Verified here**

- [`playerinfo_listener.swift`](probes/playerinfo_listener.swift) compiles and listens without a
  permission prompt. A passive 60 s run, with Music open and stopped, received no events.
- With a private test notification name and a made-up payload, the script received the event and
  printed its keys. This checks the script, **not** Music's behaviour.

**From documentation and third parties** (Apple does not document this notification)

- It is undocumented and Apple could change it. Music sends several per change, the first may carry the
  old state, and it also posts a `com.apple.iTunes.playerInfo` copy. One play was once missed just
  after the listener started
  ([km-music-trigger](https://github.com/JonLaliberte/km-music-trigger)).
- The payload reportedly includes name, artist, album, state, total time and a persistent ID
  ([third-party note](https://github.com/tarakanof/Ember/issues/226)).

**Unverified**

- The exact keys on this macOS version.
- Whether `PersistentID` equals AppleScript's `persistent ID`. The script assumes a signed 64-bit
  number and converts it to 16-character hex; `--check-id` tests that.
- Behaviour for seek, repeat, streamed tracks that are not in the library, and radio.

**Limits by design (inference)**

- It reports player state changes, not counted plays. Completion versus skip must be inferred from
  timing, and may not agree with Music's own counts.
- There is no replay: events sent while the listener is down, asleep or logged out are lost.
- It only sees this Mac's Music app, never other devices.

### Library change notification (candidate trigger)

- **Verified:** the string behind `ITLibraryDidChangeNotification` is
  `com.apple.AMPLibraryAgent.libraryChanged`. Printing it needs no `ITLibrary` instance, and no
  permission check was logged. A listener can subscribe to the string without loading the framework.
- **Documented:** it says only that
  [something changed](https://developer.apple.com/documentation/ituneslibrary/itlibrarydidchangenotification).
- **Unverified:** whether it fires when a play count changes, how late, and whether it is posted when
  no framework client is connected. A 60 s passive run with Music stopped received nothing.

## 2. `iTunesLibrary.framework`

**Verified here**

- [`itlib_compare.swift`](probes/itlib_compare.swift) builds with Command Line `swiftc` and an ad-hoc
  signature, but `ITLibrary(apiVersion: "1.0")` fails with `NSCocoaErrorDomain` code 4097.
- The system log shows why: `AMPLibraryAgent` asked for the Media Library permission
  (`kTCCServiceMediaLibrary`), macOS denied it, and the agent refused the connection. The permission
  was attributed to the **app hosting the shell**, not the probe. No attempt was made to get around it.
- So the framework is served by `AMPLibraryAgent`, and its permission is separate from the
  Automation permission that AppleScript uses.
- The SDK header declares `playCount`, `skipCount`, `lastPlayedDate`, `skipDate`, `persistentID`,
  `artwork`, `reloadData()` and, from macOS 13, `ITLibraryDidChangeNotification`.

Artwork does not require this framework: Music's scripting dictionary also exposes track artwork
(seen in `sdef`; extraction not tested).

**From documentation**

- Access is read-only and the app
  [must be code signed](https://developer.apple.com/documentation/ituneslibrary).
- The [change notification](https://developer.apple.com/documentation/ituneslibrary/itlibrarydidchangenotification)
  says only that something changed; call `reloadData()` to see it.
- Developers report that the same 4097 error was fixed by granting Media & Apple Music access to the
  launching app, or by adding `NSAppleMusicUsageDescription`
  ([forum thread](https://developer.apple.com/forums/thread/768006)). A bundled agent should include
  that key.

**Unverified**

- Whether counts and dates match AppleScript, and how quickly they update.
- Whether it works with Music closed (likely, given the separate agent, but not tested).
- Whether its persistent IDs, formatted as `%016llX`, join to AppleScript's.
- Artwork availability, especially for streamed tracks.
- Whether an ad-hoc signed background agent keeps its permission after a rebuild. There was no signing
  identity on this Mac.

## 3. Plays made on other devices

**Verified here:** nothing. This needs a second device.

**From documentation and anecdotes**

- [Sync Library](https://support.apple.com/guide/music/musa3dd5209/mac) needs a subscription and the
  same Apple Account on each device. The page says nothing about play counts or timing.
- Users report that iPhone plays sometimes arrive about a day late, or not at all, even when playlists
  and ratings sync ([Apple Community](https://discussions.apple.com/thread/255242464),
  [another](https://discussions.apple.com/thread/255239200)). These are anecdotes, not a specification.

**Unverified:** whether counts from other devices reach this Mac, the delay, whether Music must be
open, and whether `played date` is the time of play or of sync.

## 4. MusicKit / Apple Music API

**Verified here:** nothing; no tokens or developer account were used.

**From documentation**

- [`GET /v1/me/recent/played/tracks`](https://developer.apple.com/documentation/applemusicapi/get-v1-me-recent-played-tracks)
  needs a Music User Token, returns at most 30 per request, and shows no played-at time or play count
  in its response. Total history depth is not stated. A developer reports that the related
  `/v1/me/recent/played` (resources, not tracks) rejects more than
  [10 per request and holds about 50](https://developer.apple.com/forums/thread/669720), so real
  limits may be tighter than documented.
- [`MusicRecentlyPlayedRequest`](https://developer.apple.com/documentation/musickit/musicrecentlyplayedrequest)
  is available from macOS 13.
  [`Song.lastPlayedDate`](https://developer.apple.com/documentation/musickit/song/lastplayeddate)
  (macOS 14) is described as the last play "on this device".
- [Automatic developer tokens](https://developer.apple.com/documentation/musickit/using-automatic-token-generation-for-apple-music-api)
  need an App ID with the MusicKit service and a matching bundle ID, which in practice means an Apple
  developer account and a bundled app.

**Forum reports (unconfirmed)**

- Some plays started from the Library or the user's own playlists are
  [missing from the endpoint](https://developer.apple.com/forums/thread/845320).

It might show that something was played elsewhere before the Mac's counts catch up, but without
timestamps and with reported gaps it is not worth building now.

## Manual tests

Run from Terminal in `docs/spikes/probes/`. macOS may ask for Automation and Media & Apple Music
access. Output from `--show-values` and `watch_track.sh` is personal data: do not paste it into this
public repo. Record only yes/no results and delays.

**1. Notification payload and ID**

```sh
swiftc -o /tmp/playerinfo_listener playerinfo_listener.swift
/tmp/playerinfo_listener 900 --check-id --library-change     # add --show-values to inspect locally
```

Play a library track, pause, resume, seek, skip, let one finish, repeat one, then try a streamed track
not in the library and a radio station. Note for each: event count, state, keys, and whether
`matches_applescript_current_track` is true.

For the library change notification, let a track play to the end and note whether `library_changed`
appears and how many seconds after the end. Run this before test 3, so no framework client is running.

**2. Reliability.** Leave the listener running for a day of normal use, including sleep and wake, then
quit and reopen Music. Compare the tracks it saw with play count changes from two scans.

**3. iTunesLibrary.framework.** Allow Terminal under System Settings > Privacy & Security >
Media & Apple Music if asked, then:

```sh
./run_itlib_compare.sh
```

Then get a track's ID, start the watcher, and play that track to the end:

```sh
osascript -e 'tell application "Music" to get persistent ID of current track'
swiftc -o /tmp/itlib_watch itlib_watch.swift
/tmp/itlib_watch <ID> 900
```

Note the delay until `play_count_changed=true` and whether a `change_notification` arrived. Then quit
Music on the Mac, start the watcher again and play the track on a phone, to see whether the framework
picks up changes without Music.

**4. Other devices**

```sh
./watch_track.sh <ID> 300      # polls every 5 minutes for up to 24 hours
```

Confirm Sync Library is on for both devices. Play that track to the end on an iPhone and note the
time. Record when the Mac's count and date change, and whether the date matches the play or the sync.
Repeat with: the Mac's Music app closed (open it later), the phone offline during the play, and a skip.
Keep the Mac awake, or note when it slept.
