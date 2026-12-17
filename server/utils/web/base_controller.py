"""
Base class for API controllers.

Unlike DigiScript's, request bodies are never logged: they hold a whole library.
"""

import asyncio

from couchbase.exceptions import CouchbaseException
from tornado.web import HTTPError, RequestHandler

from aw_server.logger import get_logger


class BaseAPIController(RequestHandler):
    def set_default_headers(self):
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Cache-Control", "no-store")

    async def run_blocking(self, function, *args):
        """Run database or CPU work off the event loop"""
        return await asyncio.get_running_loop().run_in_executor(
            self.application.executor, function, *args
        )

    def fail(self, status: int, message: str, **extra):
        self.set_status(status)
        self.finish({"message": message, **extra})

    def write_error(self, status_code, **kwargs):
        error = kwargs.get("exc_info", (None, None, None))[1]
        message = self._reason
        if isinstance(error, HTTPError) and error.log_message:
            message = error.log_message
        self.finish({"message": message})

    def log_exception(self, typ, value, tb):
        # Couchbase errors can quote keys and documents
        if isinstance(value, CouchbaseException):
            get_logger().error(f"Database error: {typ.__name__}")
        else:
            super().log_exception(typ, value, tb)

    def _handle_request_exception(self, error):
        if isinstance(error, CouchbaseException):
            self.log_exception(type(error), error, error.__traceback__)
            if not self._finished:
                self.send_error(503)
            return
        super()._handle_request_exception(error)
