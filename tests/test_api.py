import asyncio
from pathlib import Path

import httpx
import pytest

from app.cache import LocalCache
from app.cache import DisabledSharedCache
from app.config import Settings
from app.main import create_app
from app.polly import DisabledSynthesizer
from app.service import AudioService
from tests.fakes import FakeSharedCache, FakeSynthesizer


@pytest.mark.asyncio
async def test_audio_endpoint_headers_and_validation(tmp_path: Path):
    config = Settings(
        aws_region="ca-central-1",
        s3_bucket="test",
        local_cache_dir=tmp_path,
        rate_limit_requests=10,
    )
    service = AudioService(
        config, LocalCache(tmp_path), FakeSharedCache(), FakeSynthesizer()
    )
    app = create_app(config, service)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/v1/audio", params={"text": "  das Haus "})
        not_modified = await client.get(
            "/v1/audio",
            params={"text": "das Haus"},
            headers={"If-None-Match": response.headers["etag"]},
        )
        invalid = await client.get("/v1/audio", params={"text": "hello123"})

    assert response.status_code == 200
    assert response.content == b"audio:das Haus"
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.headers["x-german-cache"] == "generated"
    assert "max-age=86400" in response.headers["cache-control"]
    assert response.headers["x-german-audio-version"] == "v1"
    assert response.headers["etag"]
    assert not_modified.status_code == 304
    assert not not_modified.content
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_missing_aws_configuration_fails_safely(tmp_path: Path):
    config = Settings(aws_region="", s3_bucket="", local_cache_dir=tmp_path)
    service = AudioService(
        config,
        LocalCache(tmp_path),
        DisabledSharedCache(),
        DisabledSynthesizer(),
    )
    app = create_app(config, service)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        health, ready, audio = await asyncio.gather(
            client.get("/healthz"),
            client.get("/readyz"),
            client.get("/v1/audio", params={"text": "Haus"}),
        )

    assert health.status_code == 200
    assert ready.status_code == 503
    assert audio.status_code == 503
