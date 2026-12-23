"""
Local API authentication.

The Electron shell generates a random token for every launch and passes it
in WSS_API_TOKEN. Every request must carry it in the X-WSS-Token header.
Without this, any web page open in a browser could drive this API (it
listens on a fixed localhost port) and delete or upload the user's files.

Media elements (<video>, <img>, pdf.js) cannot add headers, so the viewer
routes under /view/ also accept a *signed URL*: the app asks the backend
(with the token) to sign one file path, and the signature in the query
string authorises GET requests for that one path only, for a limited time.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sys
import time
from urllib.parse import urlencode

from starlette.datastructures import Headers, QueryParams
from starlette.responses import JSONResponse

import work

TOKEN_HEADER = "X-WSS-Token"
API_TOKEN = os.environ.get("WSS_API_TOKEN") or ""
if not API_TOKEN:
    API_TOKEN = secrets.token_urlsafe(32)
    if sys.stderr:  # None in a windowed PyInstaller build
        print(f"[backend] WSS_API_TOKEN not set; generated one for this run: {API_TOKEN}",
              file=sys.stderr)

UNAUTHENTICATED_PATHS = frozenset({"/health"})
SIGNED_PREFIX = "/view/"
SIGNATURE_TTL = 12 * 3600


def token_ok(headers) -> bool:
    supplied = headers.get(TOKEN_HEADER, "")
    return bool(supplied) and secrets.compare_digest(supplied, API_TOKEN)


def _signature(path: str, expires: int) -> str:
    mac = hmac.new(API_TOKEN.encode(), f"{path}\n{expires}".encode("utf-8"), hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()).decode().rstrip("=")


def sign_path(path: str, ttl: int = SIGNATURE_TTL) -> str:
    """Query string (p=...&e=...&s=...) that authorises GETs for *path*."""
    expires = int(time.time()) + ttl
    return urlencode({"p": path, "e": expires, "s": _signature(path, expires)})


def signature_ok(query: QueryParams) -> bool:
    path, expires, sig = query.get("p"), query.get("e"), query.get("s")
    if not path or not expires or not sig:
        return False
    try:
        exp = int(expires)
    except ValueError:
        return False
    if exp < time.time():
        return False
    return secrets.compare_digest(sig, _signature(path, exp))


class TokenAuthMiddleware:
    """Pure ASGI middleware, so streaming responses and disconnects pass through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] == "OPTIONS" \
                or scope["path"] in UNAUTHENTICATED_PATHS:
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        if token_ok(headers):
            work.patient.set(headers.get(work.PATIENT_HEADER) == "1")
            return await self.app(scope, receive, send)
        if scope["method"] in ("GET", "HEAD") and scope["path"].startswith(SIGNED_PREFIX) \
                and signature_ok(QueryParams(scope.get("query_string", b""))):
            return await self.app(scope, receive, send)
        response = JSONResponse({"detail": "Missing or invalid API token"}, status_code=401)
        await response(scope, receive, send)
