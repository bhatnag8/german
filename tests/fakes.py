from __future__ import annotations

import threading
import time


class FakeSharedCache:
    configured = True

    def __init__(self) -> None:
        self.audio: dict[str, bytes] = {}
        self.locks: dict[str, tuple[str, float]] = {}
        self.mutex = threading.Lock()
        self.put_count = 0

    def get_audio(self, key: str) -> bytes | None:
        with self.mutex:
            return self.audio.get(key)

    def put_audio(self, key: str, audio: bytes, content_type: str) -> None:
        with self.mutex:
            self.audio[key] = audio
            self.put_count += 1

    def try_acquire_lock(self, key: str, owner: str) -> bool:
        with self.mutex:
            if key in self.locks:
                return False
            self.locks[key] = (owner, time.time())
            return True

    def break_stale_lock(self, key: str, stale_seconds: float) -> bool:
        with self.mutex:
            lock = self.locks.get(key)
            if lock is None:
                return True
            if time.time() - lock[1] <= stale_seconds:
                return False
            del self.locks[key]
            return True

    def release_lock(self, key: str, owner: str) -> None:
        with self.mutex:
            lock = self.locks.get(key)
            if lock and lock[0] == owner:
                del self.locks[key]


class FakeSynthesizer:
    configured = True

    def __init__(self, delay: float = 0) -> None:
        self.calls: list[str] = []
        self.delay = delay
        self.mutex = threading.Lock()

    def synthesize(self, text: str) -> bytes:
        if self.delay:
            time.sleep(self.delay)
        with self.mutex:
            self.calls.append(text)
        return f"audio:{text}".encode()
