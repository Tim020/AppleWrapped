import json
import zlib

from marshmallow import ValidationError
from tornado.web import stream_request_body

from aw_server.logger import get_logger
from schemas.upload import UploadSchema
from services.ingest import ConflictError
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion


class BodyError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _reject_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def decode_body(body: bytes, encoding: str, limit: int) -> bytes:
    """Undo Content-Encoding, never producing more than `limit` bytes"""
    if encoding in ("", "identity"):
        data = body
    elif encoding == "gzip":
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            data = decompressor.decompress(body, limit + 1)
        except zlib.error as error:
            raise BodyError(400, "The body is not valid gzip") from error
        if len(data) <= limit and (not decompressor.eof or decompressor.unused_data):
            raise BodyError(400, "The body is not one complete gzip stream")
    else:
        raise BodyError(400, "Unsupported Content-Encoding")

    if len(data) > limit:
        raise BodyError(413, "The upload is too large")
    return data


@ApiRoute("uploads", ApiVersion.V1)
@stream_request_body
class UploadController(BaseAPIController):
    """
    Problems found before the body arrives are remembered and answered after it
    has been read and discarded. Replying at once resets the connection, and the
    client would not learn the status.
    """

    async def prepare(self):
        self._chunks = []
        self._size = 0
        self._error = None
        self._device = None

        if self.request.method != "POST":
            return

        scheme, _, token = self.request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            self._device = await self.run_blocking(
                self.application.accounts.authenticate, token.strip()
            )
        if not self._device:
            self._error = BodyError(401, "A valid device token is required")
            return

        length = self.request.headers.get("Content-Length", "")
        if length.isdigit() and int(length) > self.application.max_body:
            self._error = BodyError(413, "The upload is too large")

    def data_received(self, chunk: bytes):
        if self._error:
            return
        self._size += len(chunk)
        if self._size > self.application.max_body:
            self._chunks = []
            self._error = BodyError(413, "The upload is too large")
            return
        self._chunks.append(chunk)

    def _load(self, body: bytes, encoding: str) -> dict:
        data = decode_body(body, encoding, self.application.max_decompressed)
        try:
            payload = json.loads(data, parse_constant=_reject_constant)
        except (ValueError, RecursionError) as error:
            raise BodyError(400, "The body is not valid JSON") from error
        return UploadSchema().load(payload)

    async def post(self):
        if self._error:
            if self._error.status == 401:
                self.set_header("WWW-Authenticate", "Bearer")
            self.fail(self._error.status, str(self._error))
            return

        content_type = self.request.headers.get("Content-Type", "")
        if content_type.partition(";")[0].strip().lower() != "application/json":
            self.fail(400, "Content-Type must be application/json")
            return

        body, self._chunks = b"".join(self._chunks), []
        encoding = self.request.headers.get("Content-Encoding", "").strip().lower()
        try:
            upload = await self.run_blocking(self._load, body, encoding)
        except BodyError as error:
            self.fail(error.status, str(error))
            return
        except ValidationError as error:
            # Field names and reasons only; no values from the library
            errors = dict(list(error.normalized_messages().items())[:5])
            if "tracks" in errors and isinstance(errors["tracks"], dict):
                errors["tracks"] = dict(list(errors["tracks"].items())[:5])
            self.fail(400, "Invalid upload", errors=errors)
            return

        if upload["device_id"] != self._device["device_id"]:
            self.fail(400, "device_id does not belong to this token")
            return

        try:
            await self.run_blocking(
                self.application.ingest.accept, self._device, upload
            )
        except ConflictError:
            self.fail(409, "Different content was already sent for this collected_at")
            return

        get_logger().info(f"Stored upload of {len(upload['tracks'])} tracks")
        self.application.processor.notify()
        self.write({"status": "stored"})
