"""Schema of the upload format, version 1, and its canonical form."""

import hashlib
import json
from datetime import datetime, timedelta, timezone

from marshmallow import (
    EXCLUDE,
    Schema,
    ValidationError,
    fields,
    post_load,
    pre_load,
    validate,
    validates,
)


# A device clock this far ahead would make every later upload look late
MAX_CLOCK_SKEW = timedelta(days=1)
MAX_TRACKS = 200_000
_MAX_COUNT = 2**53
_MAX_TEXT = 10_000
_TEXT_FIELDS = ("name", "artist", "album_artist", "album", "genre", "media_kind")
# Descriptive values. A bad one becomes null: rejecting the upload would block the
# device for good over one tag, because it must not retry a 400.
_LENIENT_FIELDS = (
    *_TEXT_FIELDS,
    "compilation",
    "year",
    "duration",
    "track_number",
    "disc_number",
    "date_added",
    "played_date",
    "skipped_date",
    "rating",
    "favorited",
    "disliked",
)


def format_utc(moment: datetime) -> str:
    naive = moment.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)
    return f"{naive.isoformat()}Z"


class UtcTimestamp(fields.Field):
    """An ISO 8601 time with an offset, normalised to YYYY-MM-DDTHH:MM:SSZ"""

    def _deserialize(self, value, attr, data, **kwargs):
        try:
            moment = datetime.fromisoformat(value)
            if moment.tzinfo is None:
                raise ValueError("no offset")
            return format_utc(moment)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValidationError("Not an ISO 8601 UTC timestamp") from error


def _optional(field_class, **kwargs):
    return field_class(allow_none=True, load_default=None, **kwargs)


def _count():
    return _optional(
        fields.Integer, strict=True, validate=validate.Range(0, _MAX_COUNT)
    )


def _text():
    return _optional(fields.String)


def _flag():
    return _optional(fields.Boolean, truthy={True}, falsy={False})


class TrackSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    @pre_load
    def clean(self, data, **kwargs):
        if not isinstance(data, dict):
            return data
        cleaned = {}
        for key, value in data.items():
            if value == "":
                value = None
            if key in _TEXT_FIELDS and isinstance(value, str):
                # Lone surrogates cannot be stored
                value = value.encode("utf-8", "replace").decode()[:_MAX_TEXT]
            if key in _LENIENT_FIELDS and value is not None:
                try:
                    self.fields[key].deserialize(value)
                except ValidationError:
                    value = None
            cleaned[key] = value
        return cleaned

    persistent_id = fields.String(
        required=True, validate=validate.Regexp(r"^[0-9A-Fa-f]{1,64}\Z")
    )
    name = _text()
    artist = _text()
    album_artist = _text()
    album = _text()
    compilation = _flag()
    genre = _text()
    year = _count()
    duration = _optional(fields.Float, validate=validate.Range(0, 1_000_000))
    track_number = _count()
    disc_number = _count()
    media_kind = _text()
    date_added = _optional(UtcTimestamp)
    played_count = _count()
    skipped_count = _count()
    played_date = _optional(UtcTimestamp)
    skipped_date = _optional(UtcTimestamp)
    rating = _optional(fields.Integer, strict=True, validate=validate.Range(0, 100))
    favorited = _flag()
    disliked = _flag()


class UploadSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    schema_version = fields.Integer(
        required=True, strict=True, validate=validate.Equal(1)
    )
    collected_at = UtcTimestamp(required=True)
    device_id = fields.UUID(required=True)
    source = fields.String(required=True, validate=validate.Equal("apple_music"))
    tracks = fields.List(
        fields.Nested(TrackSchema),
        required=True,
        validate=validate.Length(max=MAX_TRACKS),
    )

    @pre_load
    def check_object(self, data, **kwargs):
        if not isinstance(data, dict):
            raise ValidationError("The body must be a JSON object")
        return data

    @validates("collected_at")
    def check_not_future(self, value, **kwargs):
        if value > format_utc(datetime.now(timezone.utc) + MAX_CLOCK_SKEW):
            raise ValidationError("Is in the future; check the device clock")

    @post_load
    def canonical(self, data, **kwargs):
        data["device_id"] = str(data["device_id"])
        data["tracks"].sort(key=lambda track: track["persistent_id"])
        ids = [track["persistent_id"] for track in data["tracks"]]
        if len(ids) != len(set(ids)):
            raise ValidationError("Duplicate persistent_id", "tracks")
        return data


def payload_hash(upload: dict) -> str:
    """sha256 of a loaded upload: normalised, tracks sorted, keys sorted"""
    canonical = json.dumps(upload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()
