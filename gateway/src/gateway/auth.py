"""Optional password, and refusing requests that other websites make through a visitor's browser."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from http.cookies import CookieError, SimpleCookie

from starlette.responses import Response

COOKIE = "ai_studio_session"
SESSION_SECONDS = 30 * 24 * 3600
OPEN_PATHS = {"/api/health"}  # for the container's health check


class GuardMiddleware:
    """HTTP basic auth ("user:password"; empty for none) with a session cookie.

    The cookie is there for the embedded web UI: it is on another port of the same host, and browsers send
    cookies, but not passwords, to every port. Plain ASGI on purpose: under an ``@app.middleware("http")``
    function, ``request.is_disconnected()`` never notices that the client has gone.
    """

    def __init__(self, app, password: str = ""):
        self.app = app
        self.password = password.encode()

    def _sign(self, expires: str) -> str:
        return hmac.new(b"ai-studio-session" + hashlib.sha256(self.password).digest(), expires.encode(), "sha256").hexdigest()

    def new_session(self) -> str:
        expires = str(int(time.time()) + SESSION_SECONDS)
        return f"{expires}.{self._sign(expires)}"

    def _valid_session(self, value: str) -> bool:
        expires, _, signature = value.partition(".")
        return secrets.compare_digest(signature.encode(), self._sign(expires).encode()) and expires.isdigit() and int(expires) > time.time()

    def _valid_key(self, headers: dict[bytes, bytes]) -> bool:
        """API clients that can only send a key (OpenAI's and Anthropic's) use the password as the key."""
        key = headers.get(b"x-api-key") or headers.get(b"authorization", b"").removeprefix(b"Bearer ")
        return secrets.compare_digest(key, self.password.partition(b":")[2])

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k, v in scope["headers"]}
        harmless = scope["type"] == "http" and scope["method"] in ("GET", "HEAD", "OPTIONS")
        if headers.get(b"sec-fetch-site") == b"cross-site" and not harmless:
            return await self._refuse(scope, receive, send, Response("Refused: this request comes from another website", 403))
        if not self.password or (scope["type"] == "http" and scope["path"] in OPEN_PATHS):
            return await self.app(scope, receive, send)

        # http and https each have their own: browsers don't let one replace the other's cookie.
        secure = scope["scheme"] in ("https", "wss")
        name = COOKIE + ("_tls" if secure else "")
        try:
            cookie = SimpleCookie(headers.get(b"cookie", b"").decode("latin-1")).get(name)
        except CookieError:
            cookie = None
        if cookie is not None and self._valid_session(cookie.value):
            return await self.app(scope, receive, send)
        if self._valid_key(headers):
            return await self.app(scope, receive, send)
        if not secrets.compare_digest(headers.get(b"authorization", b""), b"Basic " + base64.b64encode(self.password)):
            refusal = Response("Username and password needed", 401, {"WWW-Authenticate": 'Basic realm="AI Studio", charset="UTF-8"'})
            return await self._refuse(scope, receive, send, refusal)

        session = f"{name}={self.new_session()}; Path=/; Max-Age={SESSION_SECONDS}; HttpOnly; SameSite=Lax" + ("; Secure" if secure else "")

        async def with_cookie(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), (b"set-cookie", session.encode())]}
            await send(message)

        await self.app(scope, receive, with_cookie)

    @staticmethod
    async def _refuse(scope, receive, send, response: Response):
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        await response(scope, receive, send)
