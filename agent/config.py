"""Server URL and device token, kept in a file only this user can read"""

import json
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from agent.files import write_private


class ConfigError(ValueError):
    """The configuration is missing or unusable"""


@dataclass(frozen=True)
class Config:
    server_url: str
    token: str = field(repr=False)


def make_config(server_url, token):
    """Validate the values and return them as a Config"""
    server_url = server_url.strip().rstrip("/")
    try:
        parts = urlsplit(server_url)
        parts.port  # raises if the port is not a number
    except ValueError as e:
        raise ConfigError("The server URL is not valid") from e

    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError("The server URL must start with http:// or https://")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError("The server URL must not contain a login, query or fragment")

    token = token.strip()
    if not token or not all("!" <= character <= "~" for character in token):
        raise ConfigError("The token must be non-empty, printable and without spaces")

    return Config(server_url, token)


def load_config(path):
    try:
        data = json.loads(path.read_text())
        return make_config(data["server_url"], data["token"])
    except FileNotFoundError as e:
        raise ConfigError("Not configured. Run: python3 -m agent configure") from e
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise ConfigError(f"Cannot use {path}. Run configure again") from e


def save_config(path, config):
    data = {"server_url": config.server_url, "token": config.token}
    write_private(path, json.dumps(data).encode())
