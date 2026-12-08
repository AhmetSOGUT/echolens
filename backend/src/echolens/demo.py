"""What keeps a public demo safe: read-only mode and per-client rate limits.

- Read-only mode refuses every request that could change the archive (any method but a
  read), except asking, which only reads it.
- The rate limit caps how many questions each client asks per minute, so one visitor can't
  use up the free providers' quotas. It is counted in this process's memory: the demo runs
  one API process (see docs/adr/0007-public-demo-mode.md).
"""

import math
import time
from collections import deque
from collections.abc import Callable

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

READ_ONLY_DETAIL = (
    "This is a read-only demo: you can browse the archive and ask it questions, but not "
    "change it. Run EchoLens yourself to add your own recordings."
)

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Requests that only read the archive although they aren't GETs.
_READS = frozenset({("POST", "/ask")})
# Past this many clients, those not seen in the last window are forgotten.
_CLIENTS_KEPT = 1000


class ReadOnlyMiddleware:
    """Refuses, with 403, every request that could change the archive."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            method, path = scope["method"], scope["path"].rstrip("/") or "/"
            if method not in _READ_METHODS and (method, path) not in _READS:
                response = JSONResponse({"detail": READ_ONLY_DETAIL}, status_code=403)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def client_address(request: Request, trusted_proxies: int) -> str:
    """The address a request comes from. Behind `trusted_proxies` proxies, each of which
    appends the address it saw to X-Forwarded-For, that is the entry the outermost proxy
    appended: the entries before it are whatever the client sent, so can't be trusted. With
    fewer entries than proxies the setting is wrong, and the address connecting is used."""
    if trusted_proxies > 0:
        forwarded = [
            entry.strip()
            for header in request.headers.getlist("x-forwarded-for")
            for entry in header.split(",")
            if entry.strip()
        ]
        if len(forwarded) >= trusted_proxies:
            return forwarded[-trusted_proxies]
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """At most `limit` hits per client in any `window_seconds` (a sliding window)."""

    def __init__(
        self,
        limit: int,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def hit(self, client: str) -> float | None:
        """Count a hit by `client`. None when it is allowed; otherwise it isn't counted, and
        this is how many seconds until the client may try again."""
        now = self._clock()
        self._forget_idle_clients(now)
        hits = self._hits.setdefault(client, deque())
        while hits and hits[0] <= now - self.window_seconds:
            hits.popleft()
        if len(hits) >= self.limit:
            return hits[0] + self.window_seconds - now
        hits.append(now)
        return None

    def _forget_idle_clients(self, now: float) -> None:
        """Keep memory bounded by the clients seen in the last window."""
        if len(self._hits) < _CLIENTS_KEPT:
            return
        cutoff = now - self.window_seconds
        self._hits = {c: h for c, h in self._hits.items() if h and h[-1] > cutoff}


def retry_after(seconds: float) -> str:
    """A Retry-After header's whole seconds, never 0."""
    return str(max(1, math.ceil(seconds)))
