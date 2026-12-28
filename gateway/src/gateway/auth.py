"""Optional password, and refusing requests that other websites make through a visitor's browser."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from http.cookies import CookieError, SimpleCookie
from typing import TYPE_CHECKING, Callable, Optional

from starlette.responses import HTMLResponse, JSONResponse, Response

from .login_page import LOGIN_PAGE

if TYPE_CHECKING:
    from .preferences import Preferences

COOKIE = "ai_studio_session"
SESSION_SECONDS = 30 * 24 * 3600
OPEN_PATHS = {"/api/health"}  # for the container's health check
LOGIN_PATH = "/api/login"
LOGIN_BYTES = 10_000
# Hashing is slow on purpose. Few threads: someone trying out passwords shouldn't slow down everything else.
HASHING = ThreadPoolExecutor(2, "password")
_MEMORY_KEY = secrets.token_bytes(32)


def _hash(text: bytes, salt: bytes) -> bytes:
    return hashlib.scrypt(text, salt=salt, n=2**14, r=8, p=1)


class Password:
    """A password, kept as a hash. ``user``: the name that has to come with it in basic auth; None: any."""

    def __init__(self, salt: bytes, digest: bytes, user: Optional[bytes] = None):
        self.salt, self.digest, self.user = salt, digest, user
        self._seen: Optional[bytes] = None  # a quick hash of the right one, so that only the first request is slow

    @classmethod
    def new(cls, text: str) -> "Password":
        salt = secrets.token_bytes(16)
        return cls(salt, _hash(text.encode(), salt))

    @classmethod
    def from_auth(cls, auth: str) -> "Password":
        """From "user:password". The salt is always the same one, so sessions survive a restart."""
        user, _, text = auth.encode().partition(b":")
        salt = hashlib.sha256(b"ai-studio:" + user).digest()[:16]
        return cls(salt, _hash(text, salt), user)

    async def matches(self, text: bytes) -> bool:
        quick = hmac.digest(_MEMORY_KEY, text, "sha256")
        if self._seen is not None and secrets.compare_digest(self._seen, quick):
            return True
        digest = await asyncio.get_running_loop().run_in_executor(HASHING, _hash, text, self.salt)
        if not secrets.compare_digest(digest, self.digest):
            return False
        self._seen = quick
        return True

    # Sessions are signed with the hash, so a new password ends them all.

    def _sign(self, expires: str) -> str:
        return hmac.new(b"ai-studio-session" + self.salt + self.digest, expires.encode(), "sha256").hexdigest()

    def _valid_session(self, value: str) -> bool:
        expires, _, signature = value.partition(".")
        return secrets.compare_digest(signature.encode(), self._sign(expires).encode()) and expires.isdigit() and int(expires) > time.time()

    def has_session(self, scope, headers: dict[bytes, bytes]) -> bool:
        try:
            cookie = SimpleCookie(headers.get(b"cookie", b"").decode("latin-1")).get(_cookie_name(scope))
        except CookieError:
            return False
        return cookie is not None and self._valid_session(cookie.value)

    def session_cookie(self, scope) -> str:
        """The Set-Cookie header that signs a browser in."""
        expires = str(int(time.time()) + SESSION_SECONDS)
        secure = "; Secure" if _secure(scope) else ""
        return f"{_cookie_name(scope)}={expires}.{self._sign(expires)}; Path=/; Max-Age={SESSION_SECONDS}; HttpOnly; SameSite=Lax{secure}"


def raw_path(scope) -> str:
    """The path as it was sent, with its escaped characters."""
    raw = scope.get("raw_path")
    return raw.decode("latin-1").split("?")[0] if raw else scope["path"]


def _secure(scope) -> bool:
    return scope["scheme"] in ("https", "wss")


def _cookie_name(scope) -> str:
    """http and https each have their own: browsers don't let one replace the other's cookie."""
    return COOKIE + ("_tls" if _secure(scope) else "")


def from_own_page(headers) -> bool:
    """Whether a websocket was opened by one of our own pages, or by a program, which has no Origin. Browsers let every website
    open one to any address, and only tell which website it was."""
    origin = headers.get("origin")
    if origin is None:
        return True
    host = origin.partition("://")[2].lower()  # nothing in "null", which sandboxed pages send
    return bool(host) and host in (headers.get("host", "").lower(), headers.get("x-forwarded-host", "").lower())


def _basic(authorization: bytes) -> Optional[tuple[bytes, bytes]]:
    scheme, _, value = authorization.partition(b" ")
    if scheme.lower() != b"basic":
        return None
    try:
        user, _, text = base64.b64decode(value.strip(), validate=True).partition(b":")
    except binascii.Error:
        return None
    return user, text


def _key(headers: dict[bytes, bytes]) -> Optional[bytes]:
    """The password as a key, which is all that programs for OpenAI's and Anthropic's API can send."""
    if key := headers.get(b"x-api-key"):
        return key
    scheme, _, value = headers.get(b"authorization", b"").partition(b" ")
    return value.strip() if scheme.lower() == b"bearer" else None


class GuardMiddleware:
    """Asks for the password while there is one: from API clients in a header, from browsers on a page of its own
    that starts a session.

    The session is a cookie because of the embedded web UI: it is on another port of the same host, and browsers
    send cookies, but not passwords, to every port. Plain ASGI on purpose: under an ``@app.middleware("http")``
    function, ``request.is_disconnected()`` never notices that the client has gone.
    """

    def __init__(self, app, preferences: "Preferences", is_open: Callable[[str, str], bool] = lambda method, path: False):
        """``is_open``: whether everyone may send a request with this method to this path."""
        self.app = app
        self.preferences = preferences
        self.is_open = is_open

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        http = scope["type"] == "http"
        headers = {k.lower(): v for k, v in scope["headers"]}
        harmless = http and scope["method"] in ("GET", "HEAD", "OPTIONS")
        if headers.get(b"sec-fetch-site") == b"cross-site" and not harmless:
            return await self._refuse(scope, receive, send, Response("Refused: this request comes from another website", 403))
        password = self.preferences.password
        if http and scope["path"] == LOGIN_PATH and scope["method"] == "POST":
            return await (await self._login(password, scope, receive))(scope, receive, send)
        if password is None or (http and (scope["path"] in OPEN_PATHS or self.is_open(scope["method"], raw_path(scope)))) or password.has_session(scope, headers):
            return await self.app(scope, receive, send)

        basic = _basic(headers.get(b"authorization", b""))
        if basic and password.user in (None, basic[0]) and await password.matches(basic[1]):
            return await self.app(scope, receive, self._with_cookie(send, password.session_cookie(scope)))
        key = _key(headers)
        if key and await password.matches(key):
            return await self.app(scope, receive, send)

        # "Bearer", because for "Basic" browsers open a window of their own, also in the middle of using the web UI.
        challenge = {"WWW-Authenticate": 'Bearer realm="AI Studio"', "Cache-Control": "no-store"}
        if http and scope["method"] == "GET" and b"text/html" in headers.get(b"accept", b""):
            return await self._refuse(scope, receive, send, HTMLResponse(LOGIN_PAGE, 401, challenge))
        detail = "Password needed. Send it in a header: Authorization: Bearer <password>"
        await self._refuse(scope, receive, send, JSONResponse({"detail": detail}, 401, challenge))

    @staticmethod
    async def _login(password: Optional[Password], scope, receive) -> Response:
        body = b""
        while len(body) <= LOGIN_BYTES:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        try:
            text = json.loads(body)["password"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            return JSONResponse({"detail": 'Send {"password": "..."}'}, 400)
        if password is None:
            return Response(status_code=204)
        if not await password.matches(text.encode("utf-8", "replace")):
            return JSONResponse({"detail": "Wrong password"}, 401)
        return Response(status_code=204, headers={"Set-Cookie": password.session_cookie(scope)})

    @staticmethod
    def _with_cookie(send, cookie: str):
        async def with_cookie(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), (b"set-cookie", cookie.encode())]}
            await send(message)

        return with_cookie

    @staticmethod
    async def _refuse(scope, receive, send, response: Response):
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        await response(scope, receive, send)
