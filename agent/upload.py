"""Send queued scans to the server"""

import http.client
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass


logger = logging.getLogger(__name__)

UPLOAD_PATH = "/api/v1/uploads"
TIMEOUT_SECONDS = 60
# The server will never accept these as they are
REJECTED_STATUSES = (400, 409, 413)


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """
    Treat redirects as errors. urllib would turn the POST into a GET, whose 200
    would look like a stored upload, and would send the token to the new address.
    """

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirects)


@dataclass
class UploadResult:
    sent: int = 0
    rejected: int = 0
    # None, "token" or "retry"
    problem: str | None = None
    message: str = ""


def _post(config, body):
    """Return the HTTP status of one upload"""
    request = urllib.request.Request(
        config.server_url + UPLOAD_PATH,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {config.token}",
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
    )
    try:
        with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as e:
        e.close()
        return e.code


def send_pending(config, outbox):
    """
    Upload queued scans, oldest first, stopping at the first one that has to be
    kept so that scans always arrive in order
    """
    result = UploadResult()

    for path in outbox.pending():
        try:
            status = _post(config, path.read_bytes())
        except (OSError, http.client.HTTPException) as e:
            reason = getattr(e, "reason", e)
            result.problem = "retry"
            result.message = f"Could not reach the server, will retry: {reason}"
            break

        if status == 200:
            path.unlink()
            result.sent += 1
        elif status in REJECTED_STATUSES:
            outbox.reject(path)
            result.rejected += 1
            logger.error(
                f"Server rejected {path.name} with status {status}, moved to "
                f"{outbox.rejected_directory}"
            )
        elif status == 401:
            result.problem = "token"
            result.message = (
                "The server did not accept the token. Queued scans are kept. "
                "Run: python3 -m agent configure"
            )
            break
        else:
            result.problem = "retry"
            result.message = (
                f"Server answered with status {status}, will retry. "
                "Check the server URL if this continues"
            )
            break

    return result
