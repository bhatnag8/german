from __future__ import annotations

import asyncio
import hmac
import time
from collections import defaultdict, deque

from fastapi import Request


class RateLimiter:
    def __init__(self, requests: int, window_seconds: int) -> None:
        self.limit = requests
        self.window = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()
        self._operations = 0

    async def allow(self, identity: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self.window
        async with self._lock:
            queue = self._events[identity]
            while queue and queue[0] <= cutoff:
                queue.popleft()
            if len(queue) >= self.limit:
                return False
            queue.append(now)
            self._operations += 1
            if self._operations % 1000 == 0:
                empty = [key for key, values in self._events.items() if not values]
                for key in empty:
                    self._events.pop(key, None)
            return True


def client_identity(request: Request, trust_forwarded: bool) -> str:
    if trust_forwarded:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def token_is_valid(request: Request, expected: str) -> bool:
    if not expected:
        return True
    supplied = request.headers.get("x-api-token", "")
    if not supplied:
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
    return hmac.compare_digest(supplied.encode(), expected.encode())
