from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    aws_region: str
    s3_bucket: str
    s3_audio_prefix: str = "audio"
    s3_lock_prefix: str = "locks"
    polly_engine: str = "generative"
    polly_voice_id: str = "Vicki"
    polly_language_code: str = "de-DE"
    polly_sample_rate: str = "24000"
    polly_output_format: str = "mp3"
    cache_version: str = "v1"
    local_cache_dir: Path = Path("/var/lib/german-audio/cache")
    lock_stale_seconds: float = 30.0
    lock_wait_seconds: float = 15.0
    lock_poll_seconds: float = 0.15
    max_text_chars: int = 160
    rate_limit_requests: int = 90
    rate_limit_window_seconds: int = 60
    api_token: str = ""
    trust_x_forwarded_for: bool = False
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            aws_region=os.getenv("AWS_REGION", ""),
            s3_bucket=os.getenv("S3_BUCKET", ""),
            s3_audio_prefix=os.getenv("S3_AUDIO_PREFIX", "audio").strip("/"),
            s3_lock_prefix=os.getenv("S3_LOCK_PREFIX", "locks").strip("/"),
            polly_engine=os.getenv("POLLY_ENGINE", "generative"),
            polly_voice_id=os.getenv("POLLY_VOICE_ID", "Vicki"),
            polly_language_code=os.getenv("POLLY_LANGUAGE_CODE", "de-DE"),
            polly_sample_rate=os.getenv("POLLY_SAMPLE_RATE", "24000"),
            polly_output_format=os.getenv("POLLY_OUTPUT_FORMAT", "mp3"),
            cache_version=os.getenv("AUDIO_CACHE_VERSION", "v1"),
            local_cache_dir=Path(
                os.getenv("LOCAL_CACHE_DIR", "/var/lib/german-audio/cache")
            ),
            lock_stale_seconds=_float("LOCK_STALE_SECONDS", 30.0),
            lock_wait_seconds=_float("LOCK_WAIT_SECONDS", 15.0),
            lock_poll_seconds=_float("LOCK_POLL_SECONDS", 0.15),
            max_text_chars=_int("MAX_TEXT_CHARS", 160),
            rate_limit_requests=_int("RATE_LIMIT_REQUESTS", 90),
            rate_limit_window_seconds=_int("RATE_LIMIT_WINDOW_SECONDS", 60),
            api_token=os.getenv("API_TOKEN", ""),
            trust_x_forwarded_for=_bool("TRUST_X_FORWARDED_FOR", False),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )

    @property
    def aws_configured(self) -> bool:
        return bool(self.aws_region and self.s3_bucket)

    def audio_identity(self) -> dict[str, str]:
        return {
            "cache_version": self.cache_version,
            "engine": self.polly_engine,
            "language_code": self.polly_language_code,
            "output_format": self.polly_output_format,
            "sample_rate": self.polly_sample_rate,
            "voice_id": self.polly_voice_id,
        }
