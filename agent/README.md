# Apple Wrapped agent

Runs on your Mac. It reads the Music library and uploads a snapshot to your
server. It has no database and computes no statistics. Local file paths are not
sent, and Music is only read, never controlled or launched.

Needs macOS and Python 3.10 or newer. No packages to install. The `python3` that
comes with macOS is too old, so use one from Homebrew, pyenv or python.org.

## Set up

Run these from the repository root:

```sh
python3 -m agent configure --server https://your-server:8080   # asks for the token
python3 -m agent run        # one scan and upload, with Music open
python3 -m agent install    # then run every hour
```

| Command | What it does |
| --- | --- |
| `device-id` | Show the random ID that identifies this Mac |
| `configure` | Set the server URL and token |
| `run` | Scan and upload once |
| `status` | Show the queue, the schedule and the result of the last run |
| `install [--every MINUTES]` | Install the LaunchAgent (default 60) |
| `uninstall` | Remove the LaunchAgent, keeping settings and queued scans |

The token is stored in `config.json`, readable only by your user. Over plain
`http://` it is sent unencrypted.

`install` copies the code to `~/Library/Application Support/AppleWrapped/app`,
so run it again after updating. The LaunchAgent uses the Python shown by
`install`; choose another with `--python`.

## Permission

macOS asks whether the program may control Music. Allow it. If scans report
`no permission`, enable Music for it in System Settings > Privacy & Security >
Automation. The scheduled agent is a different program from your terminal as far
as macOS is concerned, so it may ask again after `install`. Keep Music open for
that first run.

## Schedule and sleep

Runs happen on the hour, and once at login. If the Mac is asleep at that time,
one run happens when it wakes. Nothing happens while it is shut down. If Music is
not running, the scan is skipped and queued scans are still sent.

## Uploads

Each scan is first saved to `outbox/`, then sent oldest first.

| Server answer | Result |
| --- | --- |
| 200 | Deleted from the queue |
| 400, 409, 413 | Moved to `rejected/`, not retried |
| 401 | Kept; run `configure` with a valid token |
| Anything else, or unreachable | Kept and retried on the next run |

To retry a rejected scan, move it back to `outbox/`. The queue has no size limit.

## Files

Everything is in `~/Library/Application Support/AppleWrapped`, except logs, which
are in `~/Library/Logs/AppleWrapped` (`agent.log`, and `launchd.log` for
failures to start).

## Tests

From the repository root, with the development dependencies installed:

```sh
pytest agent/tests
```
