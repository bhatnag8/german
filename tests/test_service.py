import asyncio
from pathlib import Path

import pytest

from app.cache import LocalCache
from app.config import Settings
from app.service import AudioService
from app.text import audio_cache_key
from tests.fakes import FakeSharedCache, FakeSynthesizer


def settings(tmp_path: Path) -> Settings:
    return Settings(
        aws_region="ca-central-1",
        s3_bucket="test",
        local_cache_dir=tmp_path,
        lock_poll_seconds=0.005,
        lock_wait_seconds=1,
    )


@pytest.mark.asyncio
async def test_local_hit_skips_s3_and_polly(tmp_path):
    config = settings(tmp_path)
    local = LocalCache(tmp_path)
    shared = FakeSharedCache()
    synth = FakeSynthesizer()
    key = audio_cache_key("Haus", config.audio_identity())
    local.put(key, b"local-audio")

    result = await AudioService(config, local, shared, synth).get("Haus")

    assert result.audio == b"local-audio"
    assert result.cache_status == "local"
    assert synth.calls == []


@pytest.mark.asyncio
async def test_s3_hit_populates_local_cache(tmp_path):
    config = settings(tmp_path)
    local = LocalCache(tmp_path)
    shared = FakeSharedCache()
    synth = FakeSynthesizer()
    key = audio_cache_key("Baum", config.audio_identity())
    shared.audio[key] = b"s3-audio"

    result = await AudioService(config, local, shared, synth).get("Baum")

    assert result.cache_status == "s3"
    assert result.audio == b"s3-audio"
    assert local.get(key) == b"s3-audio"
    assert synth.calls == []


@pytest.mark.asyncio
async def test_true_miss_generates_uploads_and_caches(tmp_path):
    config = settings(tmp_path)
    local = LocalCache(tmp_path)
    shared = FakeSharedCache()
    synth = FakeSynthesizer()
    key = audio_cache_key("Schmetterling", config.audio_identity())

    result = await AudioService(config, local, shared, synth).get("Schmetterling")

    assert result.cache_status == "generated"
    assert result.audio == b"audio:Schmetterling"
    assert synth.calls == ["Schmetterling"]
    assert shared.audio[key] == result.audio
    assert local.get(key) == result.audio
    assert shared.locks == {}


@pytest.mark.asyncio
async def test_local_singleflight_deduplicates_concurrent_generation(tmp_path):
    config = settings(tmp_path)
    shared = FakeSharedCache()
    synth = FakeSynthesizer(delay=0.05)
    service = AudioService(config, LocalCache(tmp_path), shared, synth)

    results = await asyncio.gather(
        *(service.get("Zwischenlagerung") for _ in range(12))
    )

    assert [result.audio for result in results] == [
        b"audio:Zwischenlagerung"
    ] * 12
    assert synth.calls == ["Zwischenlagerung"]
    assert shared.put_count == 1


@pytest.mark.asyncio
async def test_cross_node_lock_waits_for_shared_result(tmp_path):
    config_a = settings(tmp_path / "a")
    config_b = settings(tmp_path / "b")
    shared = FakeSharedCache()
    synth = FakeSynthesizer(delay=0.05)
    service_a = AudioService(config_a, LocalCache(tmp_path / "a"), shared, synth)
    service_b = AudioService(config_b, LocalCache(tmp_path / "b"), shared, synth)

    first, second = await asyncio.gather(
        service_a.get("Eichhörnchen"), service_b.get("Eichhörnchen")
    )

    assert first.audio == second.audio == "audio:Eichhörnchen".encode()
    assert synth.calls == ["Eichhörnchen"]
    assert shared.put_count == 1
    assert {first.cache_status, second.cache_status} <= {
        "generated",
        "s3-wait",
        "s3",
        "s3-race",
    }
