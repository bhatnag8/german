from __future__ import annotations

from typing import Protocol

from botocore.exceptions import BotoCoreError, ClientError

from .cache import BackendUnavailable
from .config import Settings


class Synthesizer(Protocol):
    configured: bool
    def synthesize(self, text: str) -> bytes: ...


class DisabledSynthesizer:
    configured = False

    def synthesize(self, text: str) -> bytes:
        raise BackendUnavailable("AWS Polly is not configured")


class PollySynthesizer:
    configured = True

    def __init__(self, client, settings: Settings) -> None:
        self.client = client
        self.settings = settings

    def synthesize(self, text: str) -> bytes:
        try:
            response = self.client.synthesize_speech(
                Engine=self.settings.polly_engine,
                LanguageCode=self.settings.polly_language_code,
                OutputFormat=self.settings.polly_output_format,
                SampleRate=self.settings.polly_sample_rate,
                Text=text,
                TextType="text",
                VoiceId=self.settings.polly_voice_id,
            )
            stream = response.get("AudioStream")
            if stream is None:
                raise BackendUnavailable("Polly returned no audio stream")
            audio = stream.read()
            if not audio:
                raise BackendUnavailable("Polly returned empty audio")
            return audio
        except (BotoCoreError, ClientError) as exc:
            raise BackendUnavailable("Polly synthesis failed") from exc
