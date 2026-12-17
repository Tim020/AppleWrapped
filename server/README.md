# Apple Wrapped server

Receives library snapshots from the device agent, turns them into play and skip
records in Couchbase, and reports on them. The design is in
[`docs/data-model.md`](../docs/data-model.md).

## Requirements

- An existing Couchbase Community 8.0 cluster with the Data, Index and Query
  services. The server creates its bucket, scope, collections and indexes; it
  does not initialise nodes.
- A Couchbase user with the Full Admin role (needed to create the bucket).

## Settings

Set `APPLEWRAPPED_<NAME>` in the environment, or put the names in lower case in a
JSON file given with `--settings_path` (default `conf/applewrapped.json`).
`COUCHBASE_*` variables are not read.

| Name | Default | |
|---|---|---|
| `COUCHBASE_CONNECTION_STRING` | `couchbase://localhost` | |
| `COUCHBASE_USERNAME`, `COUCHBASE_PASSWORD` | none | required |
| `COUCHBASE_BUCKET` | `apple_wrapped` | |
| `COUCHBASE_RAM_QUOTA_MB` | 768 | only used when creating the bucket |
| `BOOTSTRAP_TIMEOUT_SECONDS` | 120 | |
| `PORT` | 8080 | |
| `RAW_RETENTION_DAYS` | 183 | expiry of raw uploads |
| `MAX_BODY_MB` | 64 | request body as sent |
| `MAX_DECOMPRESSED_MB` | 128 | after gzip |
| `LOG_LEVEL`, `LOG_PATH` | `INFO`, none | |

So the full variable is, for example, `APPLEWRAPPED_COUCHBASE_PASSWORD`.

## Run

```bash
docker build -t applewrapped-server server/
docker run -d -p 8080:8080 --env-file applewrapped.env applewrapped-server
```

Run one instance only. Tokens travel in a header, so put a TLS reverse proxy in
front of it, with a request body limit of at least 64 MB.

## Administration

```bash
python admin.py create-user --timezone Europe/London      # prints the user ID
python admin.py register-device --user <user> --device-id <from the agent> --name "Study Mac"
python admin.py revoke-device --user <user> --device-id <device>
python admin.py report --user <user> --start-date 2026-01-01 --end-date 2026-12-31
python admin.py stats --user <user>
```

In the container: `docker exec <container> python admin.py ...`. The token is
printed once. `register-device --rotate` replaces a lost one.

## API

`POST /api/v1/uploads` with `Authorization: Bearer <token>`,
`Content-Type: application/json` and optionally `Content-Encoding: gzip`.

| Status | Meaning |
|---|---|
| 200 | Stored (also for an identical re-send). Processing follows in the background |
| 400, 409 | Invalid, or different content for the same `collected_at`. Do not retry |
| 401 | Unknown or revoked token |
| 413 | Too large |
| 5xx | Retry |

`GET /api/v1/health` returns 200 once the server is serving.

## Development

```bash
cd server
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r test_requirements.txt
ruff check . && ruff format --check .
pytest                      # database tests are skipped without a password

export AW_DEV_PASSWORD=$(openssl rand -hex 16)
scripts/dev_couchbase.sh start aw-dev-couchbase   # throwaway node on localhost
AW_TEST_COUCHBASE_PASSWORD=$AW_DEV_PASSWORD pytest
scripts/dev_couchbase.sh stop aw-dev-couchbase
```

The database tests connect only to `127.0.0.1`, create their own buckets and
drop them.
