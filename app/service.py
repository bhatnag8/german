from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

from .cache import LocalCache, SharedCache
from .config import Settings
from .polly import Synthesizer
from .text import audio_cache_key, normalize_text

logger = logging.getLogger("german_audio.service")


class GenerationBusy(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AudioResult:
    audio: bytes
    key: str
    normalized_text: str
    cache_status: str
    content_type: str


class AudioService:
    def __init__(
        self,
        settings: Settings,
        local: LocalCache,
        shared: SharedCache,
        synthesizer: Synthesizer,
    ) -> None:
        self.settings = settings
        self.local = local
        self.shared = shared
        self.synthesizer = synthesizer
        self._guard = asyncio.Lock()
        self._flights: dict[str, tuple[asyncio.Lock, int]] = {}

    @property
    def ready(self) -> bool:
        return bool(self.shared.configured and self.synthesizer.configured)

    @property
    def content_type(self) -> str:
        return {
            "mp3": "audio/mpeg",
            "ogg_vorbis": "audio/ogg",
            "pcm": "audio/L16",
        }.get(self.settings.polly_output_format, "application/octet-stream")

    @asynccontextmanager
    async def _singleflight(self, key: str):
        async with self._guard:
            lock, users = self._flights.get(key, (asyncio.Lock(), 0))
            self._flights[key] = (lock, users + 1)
        await lock.acquire()
        try:
            yield
        finally:
            lock.release()
            async with self._guard:
                current_lock, users = self._flights[key]
                if users == 1:
                    self._flights.pop(key, None)
                else:
                    self._flights[key] = (current_lock, users - 1)

    async def get(self, raw_text: str) -> AudioResult:
        text = normalize_text(raw_text, self.settings.max_text_chars)
        key = audio_cache_key(text, self.settings.audio_identity())

        audio = await asyncio.to_thread(self.local.get, key)
        if audio is not None:
            return AudioResult(audio, key, text, "local", self.content_type)

        async with self._singleflight(key):
            audio = await asyncio.to_thread(self.local.get, key)
            if audio is not None:
                return AudioResult(audio, key, text, "local", self.content_type)

            audio = await asyncio.to_thread(self.shared.get_audio, key)
            if audio is not None:
                await asyncio.to_thread(self.local.put, key, audio)
                return AudioResult(audio, key, text, "s3", self.content_type)

            return await self._generate_with_distributed_lock(key, text)

    async def _generate_with_distributed_lock(
        self, key: str, text: str
    ) -> AudioResult:
        owner = uuid4().hex
        acquired = False
        deadline = time.monotonic() + self.settings.lock_wait_seconds

        while not acquired:
            acquired = await asyncio.to_thread(
                self.shared.try_acquire_lock, key, owner
            )
            if acquired:
                break

            audio = await asyncio.to_thread(self.shared.get_audio, key)
            if audio is not None:
                await asyncio.to_thread(self.local.put, key, audio)
                return AudioResult(audio, key, text, "s3-wait", self.content_type)

            recovered = await asyncio.to_thread(
                self.shared.break_stale_lock,
                key,
                self.settings.lock_stale_seconds,
            )
            if recovered:
                continue
            if time.monotonic() >= deadline:
                raise GenerationBusy("audio generation is already in progress")
            await asyncio.sleep(self.settings.lock_poll_seconds)

        try:
            # A different node may have populated S3 just before this lock.
            audio = await asyncio.to_thread(self.shared.get_audio, key)
            if audio is not None:
                await asyncio.to_thread(self.local.put, key, audio)
                return AudioResult(audio, key, text, "s3-race", self.content_type)

            audio = await asyncio.to_thread(self.synthesizer.synthesize, text)
            await asyncio.to_thread(
                self.shared.put_audio, key, audio, self.content_type
            )
            await asyncio.to_thread(self.local.put, key, audio)
            logger.info(
                "audio_generated",
                extra={"audio_key": key, "text_length": len(text)},
            )
            return AudioResult(audio, key, text, "generated", self.content_type)
        finally:
            if acquired:
                try:
                    await asyncio.to_thread(self.shared.release_lock, key, owner)
                except Exception:
                    logger.exception("lock_release_failed", extra={"audio_key": key})
