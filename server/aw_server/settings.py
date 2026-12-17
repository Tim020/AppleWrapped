"""
Settings, loaded from a JSON file with environment overrides.

Every setting KEY can be overridden by APPLEWRAPPED_KEY. The names are
deliberately not COUCHBASE_*, so that variables left in a shell for some other
tool never point this server at a cluster.
"""

import json
import os
from dataclasses import dataclass

from aw_server.logger import get_logger


ENV_PREFIX = "APPLEWRAPPED_"
DEFAULT_SETTINGS_PATH = os.path.join(
    os.path.dirname(__file__), "..", "conf", "applewrapped.json"
)


@dataclass
class SettingsObject:
    key: str
    val_type: type
    default: object
    sensitive: bool = False
    value: object = None

    def set_value(self, value):
        if value is not None and not isinstance(value, self.val_type):
            raise TypeError(
                f"Value for {self.key} is not of type {self.val_type.__name__}"
            )
        self.value = value


class Settings:
    def __init__(self, settings_path: str | None = None, environ=None, **overrides):
        self.settings: dict[str, SettingsObject] = {}
        self.init_settings()
        for setting in self.settings.values():
            setting.value = setting.default

        self._load_file(settings_path or DEFAULT_SETTINGS_PATH, bool(settings_path))
        self._load_environment(os.environ if environ is None else environ)
        for key, value in overrides.items():
            self.settings[key].set_value(value)

    def init_settings(self):
        self.define("couchbase_connection_string", str, "couchbase://localhost")
        self.define("couchbase_username", str, None)
        self.define("couchbase_password", str, None, sensitive=True)
        self.define("couchbase_bucket", str, "apple_wrapped")
        self.define("couchbase_ram_quota_mb", int, 768)
        self.define("bootstrap_timeout_seconds", int, 120)
        self.define("port", int, 8080)
        self.define("raw_retention_days", int, 183)
        self.define("max_body_mb", int, 64)
        self.define("max_decompressed_mb", int, 128)
        self.define("log_level", str, "INFO")
        self.define("log_path", str, None)

    def define(self, key, val_type, default, sensitive=False):
        if key in self.settings:
            raise KeyError(f"Setting {key} is already defined")
        self.settings[key] = SettingsObject(key, val_type, default, sensitive)

    def get(self, key):
        return self.settings[key].value

    def _load_file(self, path, required):
        if not os.path.exists(path):
            if required:
                raise FileNotFoundError(f"Settings file {path} does not exist")
            return
        with open(path, encoding="utf-8") as file_pointer:
            for key, value in json.load(file_pointer).items():
                if key not in self.settings:
                    get_logger().warning(f"Unknown setting {key} ignored")
                    continue
                self.settings[key].set_value(value)

    def _load_environment(self, environ):
        for key, setting in self.settings.items():
            raw = environ.get(ENV_PREFIX + key.upper())
            if raw is None:
                continue
            setting.set_value(int(raw) if setting.val_type is int else raw)
