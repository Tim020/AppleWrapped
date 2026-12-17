"""Users, libraries, devices and their tokens."""

import hashlib
import hmac
import secrets
import uuid
from zoneinfo import ZoneInfo

from db import keys
from db.bootstrap import utc_now


class AccountError(ValueError):
    pass


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, store):
        self.store = store

    def create_library(self, user_id: str, library_id: str | None = None) -> str:
        library_id = library_id or str(uuid.uuid4())
        self.store.insert(
            "accounts",
            keys.library(user_id, library_id),
            {
                "type": "library",
                "doc_version": 1,
                "user_id": user_id,
                "library_id": library_id,
                "baseline_at": None,
                "last_complete_at": None,
                "devices": [],
            },
        )
        return library_id

    def create_user(self, timezone: str) -> str:
        try:
            ZoneInfo(timezone)
        except (KeyError, ValueError) as error:
            raise AccountError(f"Unknown timezone {timezone}") from error

        user_id = str(uuid.uuid4())
        library_id = self.create_library(user_id)
        self.store.insert(
            "accounts",
            keys.user(user_id),
            {
                "type": "user",
                "doc_version": 1,
                "user_id": user_id,
                "timezone": timezone,
                "default_library_id": library_id,
                "created_at": utc_now(),
            },
        )
        return user_id

    def get_user(self, user_id: str) -> dict:
        found = self.store.get("accounts", keys.user(user_id))
        if not found:
            raise AccountError(f"No user {user_id}")
        return found[0]

    def register_device(
        self,
        user_id: str,
        device_id: str,
        name: str,
        new_library: bool = False,
        library_id: str | None = None,
        rotate: bool = False,
    ) -> str:
        """Return the device's token. Only its hash is stored."""
        user = self.get_user(user_id)
        try:
            device_id = str(uuid.UUID(device_id))
        except ValueError as error:
            raise AccountError("The device ID must be a UUID") from error

        key = keys.device(user_id, device_id)
        existing = self.store.get("accounts", key)
        if existing and not rotate:
            raise AccountError(
                "That device is already registered; rotate to replace its token"
            )

        if existing:
            if new_library or library_id:
                raise AccountError("A registered device cannot change library")
            library_id = existing[0]["library_id"]
        elif new_library:
            library_id = self.create_library(user_id)
        elif library_id:
            if not self.store.get("accounts", keys.library(user_id, library_id)):
                raise AccountError(f"No library {library_id}")
        else:
            library_id = user["default_library_id"]

        token = secrets.token_urlsafe(32)
        self.store.insert(
            "accounts",
            keys.token(token),
            {
                "type": "token",
                "doc_version": 1,
                "user_id": user_id,
                "device_id": device_id,
            },
        )
        self.store.upsert(
            "accounts",
            key,
            {
                "type": "device",
                "doc_version": 1,
                "user_id": user_id,
                "device_id": device_id,
                "library_id": library_id,
                "token_hash": _token_hash(token),
                "name": name,
                "revoked": False,
            },
        )
        if existing:
            self.store.remove("accounts", f"token::{existing[0]['token_hash']}")
        return token

    def revoke_device(self, user_id: str, device_id: str):
        key = keys.device(user_id, str(device_id).lower())
        found = self.store.get("accounts", key)
        if not found:
            raise AccountError("No such device")
        device, cas = found
        self.store.replace("accounts", key, {**device, "revoked": True}, cas)

    def authenticate(self, token: str) -> dict | None:
        """Return the device document for a live token, else None"""
        lookup = self.store.get("accounts", keys.token(token))
        if not lookup:
            return None
        found = self.store.get(
            "accounts",
            keys.device(lookup[0]["user_id"], lookup[0]["device_id"]),
        )
        if not found:
            return None
        device = found[0]
        if device["revoked"] or not hmac.compare_digest(
            device["token_hash"], _token_hash(token)
        ):
            return None
        return device
