"""Bound multipart input before Starlette can spool attacker-controlled bodies."""

import json
from tempfile import SpooledTemporaryFile

from app.core.config import get_settings


class ImportBodyLimitMiddleware:
    """Collect bounded bytes and replay to multipart parsing; always close spool.

    Applies without trusting Content-Length, including chunked requests. The
    1 MiB allowance covers multipart headers and bounded non-file fields; the
    parser separately enforces the configured file limit and number of parts.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") != "/api/imports/upload" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        limit = get_settings().import_max_bytes + 1024 * 1024
        headers = dict(scope.get("headers", []))
        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                excessive = int(declared) > limit or int(declared) < 0
            except ValueError:
                excessive = True
            if excessive:
                return await self._reject(send)
        with SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b") as spool:
            size = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body = message.get("body", b"")
                size += len(body)
                if size > limit:
                    return await self._reject(send)
                spool.write(body)
                if not message.get("more_body", False):
                    break
            spool.seek(0)

            async def replay():
                data = spool.read(64 * 1024)
                if data:
                    return {"type": "http.request", "body": data, "more_body": spool.tell() < size}
                return await receive()

            return await self.app(scope, replay, send)

    @staticmethod
    async def _reject(send):
        body = json.dumps({"detail": "Upload exceeds the configured request size limit."}).encode()
        await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
