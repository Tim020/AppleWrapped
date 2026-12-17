"""
Tests of queueing and uploading against a local stub server. All data is made up.
"""

import gzip
import json
import socket
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest

from agent import cli, collector, library_reader
from agent.config import Config, ConfigError, load_config, make_config, save_config
from agent.files import Paths
from agent.outbox import Outbox
from agent.upload import send_pending


TOKEN = "made-up-token"


class Stub:
    """Answers each request with the next of the given statuses, then 200"""

    def __init__(self):
        self.statuses = []
        self.requests = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                stub.requests.append((self.command, self.path, self.headers, body))
                self.reply()

            def do_GET(self):
                stub.requests.append((self.command, self.path, self.headers, b""))
                self.reply()

            def reply(self):
                status = stub.statuses.pop(0) if stub.statuses else 200
                self.send_response(status)
                if 300 <= status < 400:
                    self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def bodies(self):
        return [json.loads(gzip.decompress(r[3])) for r in self.requests]


@pytest.fixture
def stub():
    server = Stub()
    thread = threading.Thread(target=server.server.serve_forever, args=(0.01,))
    thread.start()
    yield server
    server.server.shutdown()
    server.server.server_close()
    thread.join()


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    monkeypatch.setenv("no_proxy", "*")


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path)


@pytest.fixture
def outbox(paths):
    return Outbox(paths.outbox, paths.rejected)


def queue(outbox, count):
    return [outbox.add({"number": n}) for n in range(count)]


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


class TestUpload:
    def test_request_follows_the_contract(self, stub, outbox):
        payload = {"schema_version": 1, "tracks": [{"name": "Invented \u00e9"}]}
        outbox.add(payload)

        result = send_pending(Config(stub.url + "/base", TOKEN), outbox)

        [(method, path, headers, _)] = stub.requests
        assert (method, path) == ("POST", "/base/api/v1/uploads")
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        assert headers["Content-Type"] == "application/json"
        assert headers["Content-Encoding"] == "gzip"
        assert stub.bodies() == [payload]
        assert (result.sent, result.problem) == (1, None)
        assert outbox.pending() == []

    def test_oldest_first(self, stub, outbox):
        queue(outbox, 3)

        send_pending(Config(stub.url, TOKEN), outbox)

        assert [b["number"] for b in stub.bodies()] == [0, 1, 2]

    @pytest.mark.parametrize("status", [400, 409, 413])
    def test_rejected_files_are_set_aside(self, stub, outbox, status):
        first, _ = queue(outbox, 2)
        stub.statuses = [status]

        result = send_pending(Config(stub.url, TOKEN), outbox)

        assert (result.sent, result.rejected, result.problem) == (1, 1, None)
        assert [p.name for p in outbox.rejected()] == [first.name]
        assert outbox.pending() == []

    @pytest.mark.parametrize(
        ("status", "problem"),
        [
            (401, "token"),
            (500, "retry"),
            (503, "retry"),
            (404, "retry"),
            (201, "retry"),
            (301, "retry"),
            (302, "retry"),
            (303, "retry"),
        ],
    )
    def test_files_are_kept(self, stub, outbox, status, problem):
        files = queue(outbox, 2)
        stub.statuses = [status]

        result = send_pending(Config(stub.url, TOKEN), outbox)

        assert result.problem == problem
        assert TOKEN not in result.message
        assert outbox.pending() == files
        # Nothing after the failure, and no redirect was followed
        assert len(stub.requests) == 1

    def test_unreachable_server(self, outbox):
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{unused.getsockname()[1]}"
            files = queue(outbox, 1)

            result = send_pending(Config(url, TOKEN), outbox)

        assert result.problem == "retry"
        assert outbox.pending() == files

    def test_queued_files_are_private(self, outbox, paths):
        [path] = queue(outbox, 1)

        assert mode(path) == 0o600
        assert mode(paths.outbox) == 0o700


def scan_returns(**kwargs):
    return patch.object(library_reader, "read_library", **kwargs)


class TestRunOnce:
    PAYLOAD = {"tracks": [{}, {}]}

    def test_scan_and_upload(self, stub, paths):
        with scan_returns(return_value=self.PAYLOAD) as read:
            assert collector.run_once(Config(stub.url, TOKEN), paths)

        read.assert_called_once_with(device_id_path=paths.device_id)
        assert stub.bodies() == [self.PAYLOAD]
        state = collector.read_state(paths)
        assert (state["scan"], state["upload"]) == ("ok", "ok")
        assert state["last_upload"] == state["last_run"]

    @pytest.mark.parametrize(
        ("error", "outcome", "succeeded"),
        [
            (library_reader.MusicNotRunningError(), "skipped", True),
            (library_reader.AutomationPermissionError(), "no permission", False),
            (library_reader.LibraryReadError("made-up"), "failed", False),
        ],
    )
    def test_queue_is_sent_without_a_scan(
        self, stub, paths, outbox, error, outcome, succeeded
    ):
        queue(outbox, 1)

        with scan_returns(side_effect=error):
            assert collector.run_once(Config(stub.url, TOKEN), paths) is succeeded

        assert stub.bodies() == [{"number": 0}]
        assert collector.read_state(paths)["scan"] == outcome

    def test_scan_is_queued_while_the_server_fails(self, stub, paths, outbox):
        stub.statuses = [500]
        with scan_returns(return_value=self.PAYLOAD):
            assert not collector.run_once(Config(stub.url, TOKEN), paths)
        assert len(outbox.pending()) == 1

        with scan_returns(side_effect=library_reader.MusicNotRunningError()):
            assert collector.run_once(Config(stub.url, TOKEN), paths)
        assert outbox.pending() == []

    def test_only_one_run_at_a_time(self, paths):
        with collector._exclusive(paths.lock):
            with scan_returns() as read:
                assert collector.run_once(Config("http://unused", TOKEN), paths)

        read.assert_not_called()


class TestConfig:
    def test_saved_privately(self, paths):
        save_config(paths.config, make_config("https://example.invalid/", TOKEN))

        assert mode(paths.config) == 0o600
        assert mode(paths.root) == 0o700
        assert load_config(paths.config) == Config("https://example.invalid", TOKEN)
        assert TOKEN not in repr(load_config(paths.config))

    @pytest.mark.parametrize(
        ("url", "token"),
        [
            ("example.invalid", TOKEN),
            ("ftp://example.invalid", TOKEN),
            ("http://user:pw@example.invalid", TOKEN),
            ("http://example.invalid:port", TOKEN),
            ("http://example.invalid?a=b", TOKEN),
            ("http://example.invalid", ""),
            ("http://example.invalid", "two words"),
            ("http://example.invalid", "line\r\nbreak"),
        ],
    )
    def test_invalid_values(self, url, token):
        with pytest.raises(ConfigError):
            make_config(url, token)

    @pytest.mark.parametrize("content", [None, "nonsense", "[]", "{}"])
    def test_unusable_file(self, paths, content):
        if content is not None:
            paths.root.mkdir(parents=True)
            paths.config.write_text(content)

        with pytest.raises(ConfigError):
            load_config(paths.config)


class TestCommands:
    def configure(self, paths, monkeypatch, url, token):
        monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
        monkeypatch.setattr("sys.stdin.readline", lambda: token, raising=False)
        return cli.main(["configure", "--server", url], paths)

    def test_configure_run_and_status(self, stub, paths, monkeypatch, capsys):
        assert self.configure(paths, monkeypatch, stub.url, TOKEN + "\n") == 0

        with scan_returns(return_value={"tracks": []}):
            assert cli.main(["run", "--scheduled"], paths) == 0
        capsys.readouterr()
        assert cli.main(["status"], paths) == 0

        output = capsys.readouterr().out
        assert stub.url in output
        assert "Queued scans:   0" in output
        assert "not installed" in output
        assert TOKEN not in output
        log = (paths.logs / "agent.log").read_text()
        assert "Uploaded 1" in log
        assert TOKEN not in log

    def test_blank_token_keeps_the_current_one(self, paths, monkeypatch):
        self.configure(paths, monkeypatch, "https://one.invalid", TOKEN)
        self.configure(paths, monkeypatch, "https://two.invalid", "\n")

        assert load_config(paths.config) == Config("https://two.invalid", TOKEN)

    def test_run_needs_configuration(self, paths):
        with scan_returns() as read:
            assert cli.main(["run", "--scheduled"], paths) == 1

        read.assert_not_called()

    def test_device_id(self, paths, capsys):
        cli.main(["device-id"], paths)
        first = capsys.readouterr().out
        cli.main(["device-id"], paths)

        assert capsys.readouterr().out == first == paths.device_id.read_text()
