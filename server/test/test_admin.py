import json
import uuid

import pytest

import admin


def run(capsys, store, *argv):
    admin.run(admin.parser().parse_args(list(argv)), store)
    return capsys.readouterr().out.strip()


def test_create_user_register_device_and_report(capsys, store):
    user_id = run(capsys, store, "create-user", "--timezone", "Europe/London")
    device_id = str(uuid.uuid4()).upper()
    arguments = ("--user", user_id, "--device-id", device_id, "--name", "Mac")
    token = run(capsys, store, "register-device", *arguments)

    device = admin.Accounts(store).authenticate(token)
    assert device["device_id"] == device_id.lower()
    with pytest.raises(admin.AccountError, match="already registered"):
        run(capsys, store, "register-device", *arguments)

    run(capsys, store, "revoke-device", "--user", user_id, "--device-id", device_id)
    assert admin.Accounts(store).authenticate(token) is None
    report = json.loads(run(capsys, store, "report", "--user", user_id))
    assert report["overview"]["total_plays"] == 0


@pytest.mark.parametrize(
    "arguments,message",
    [
        (("create-user", "--timezone", "Nowhere/Town"), "Unknown timezone"),
        (("stats", "--user", "nobody"), "No user"),
    ],
)
def test_errors(capsys, store, arguments, message):
    with pytest.raises(admin.AccountError, match=message):
        run(capsys, store, *arguments)
