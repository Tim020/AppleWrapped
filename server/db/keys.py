"""Document keys (docs/data-model.md section 2)."""

import hashlib
import uuid


def user(user_id):
    return f"user::{user_id}"


def device(user_id, device_id):
    return f"device::{user_id}::{device_id}"


def token(raw_token: str):
    return f"token::{hashlib.sha256(raw_token.encode()).hexdigest()}"


def library(user_id, library_id):
    return f"library::{user_id}::{library_id}"


def track(user_id, track_id):
    return f"track::{user_id}::{track_id}"


def alias(user_id, source, device_id, persistent_id):
    return f"alias::{user_id}::{source}::{device_id}::{persistent_id}"


def match(user_id, match_key: str):
    return f"match::{user_id}::{hashlib.sha256(match_key.encode()).hexdigest()}"


def state(user_id, library_id, track_id):
    return f"state::{user_id}::{library_id}::{track_id}"


def record(kind, user_id, library_id, track_id, epoch, high):
    return f"{kind}::{user_id}::{library_id}::{track_id}::{epoch}::{high}"


def upload(user_id, device_id, source, collected_at):
    return f"upload::{user_id}::{device_id}::{source}::{collected_at}"


def raw_chunk(user_id, device_id, source, collected_at, index):
    return f"raw::{user_id}::{device_id}::{source}::{collected_at}::{index}"


def new_track_id(alias_key: str) -> str:
    """Derived from the alias, so running an upload again creates the same track"""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, alias_key))
