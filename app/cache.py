from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from botocore.exceptions import BotoCoreError, ClientError

from .config import Settings


class BackendUnavailable(RuntimeError):
    pass


class SharedCache(Protocol):
    configured: bool

    def get_audio(self, key: str) -> bytes | None: ...
    def put_audio(self, key: str, audio: bytes, content_type: str) -> None: ...
    def try_acquire_lock(self, key: str, owner: str) -> bool: ...
    def break_stale_lock(self, key: str, stale_seconds: float) -> bool: ...
    def release_lock(self, key: str, owner: str) -> None: ...


class LocalCache:
    def __init__(self, root: Path, extension: str = "mp3") -> None:
        self.root = root
        self.extension = extension

    def path_for(self, key: str) -> Path:
        return self.root / key[:2] / key[2:4] / f"{key}.{self.extension}"

    def get(self, key: str) -> bytes | None:
        path = self.path_for(key)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def put(self, key: str, audio: bytes) -> None:
        path = self.path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.partial")
        try:
            with temporary.open("xb") as handle:
                handle.write(audio)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


class DisabledSharedCache:
    configured = False

    def _fail(self) -> None:
        raise BackendUnavailable(
            "AWS is not configured; set AWS_REGION and S3_BUCKET"
        )

    def get_audio(self, key: str) -> bytes | None:
        self._fail()

    def put_audio(self, key: str, audio: bytes, content_type: str) -> None:
        self._fail()

    def try_acquire_lock(self, key: str, owner: str) -> bool:
        self._fail()

    def break_stale_lock(self, key: str, stale_seconds: float) -> bool:
        self._fail()

    def release_lock(self, key: str, owner: str) -> None:
        return None


class S3SharedCache:
    configured = True

    def __init__(self, client, settings: Settings) -> None:
        self.client = client
        self.bucket = settings.s3_bucket
        self.audio_prefix = settings.s3_audio_prefix
        self.lock_prefix = settings.s3_lock_prefix
        self.extension = settings.polly_output_format

    def _audio_key(self, key: str) -> str:
        return f"{self.audio_prefix}/{key[:2]}/{key}.{self.extension}"

    def _lock_key(self, key: str) -> str:
        return f"{self.lock_prefix}/{key}.lock"

    @staticmethod
    def _not_found(exc: ClientError) -> bool:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return code in {"NoSuchKey", "404", "NotFound"} or status == 404

    @staticmethod
    def _precondition_failed(exc: ClientError) -> bool:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return code in {"PreconditionFailed", "ConditionalRequestConflict"} or status in {
            409,
            412,
        }

    def get_audio(self, key: str) -> bytes | None:
        try:
            response = self.client.get_object(
                Bucket=self.bucket, Key=self._audio_key(key)
            )
            body = response["Body"]
            try:
                return body.read()
            finally:
                body.close()
        except ClientError as exc:
            if self._not_found(exc):
                return None
            raise BackendUnavailable("S3 audio lookup failed") from exc
        except BotoCoreError as exc:
            raise BackendUnavailable("S3 audio lookup failed") from exc

    def put_audio(self, key: str, audio: bytes, content_type: str) -> None:
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=self._audio_key(key),
                Body=audio,
                ContentType=content_type,
                CacheControl="public, max-age=31536000, immutable",
                Metadata={"audio-cache-key": key},
            )
        except (BotoCoreError, ClientError) as exc:
            raise BackendUnavailable("S3 audio upload failed") from exc

    def try_acquire_lock(self, key: str, owner: str) -> bool:
        body = json.dumps({"owner": owner, "created_at": time.time()}).encode()
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=self._lock_key(key),
                Body=body,
                ContentType="application/json",
                IfNoneMatch="*",
            )
            return True
        except ClientError as exc:
            if self._precondition_failed(exc):
                return False
            raise BackendUnavailable("S3 lock acquisition failed") from exc
        except BotoCoreError as exc:
            raise BackendUnavailable("S3 lock acquisition failed") from exc

    def break_stale_lock(self, key: str, stale_seconds: float) -> bool:
        lock_key = self._lock_key(key)
        try:
            head = self.client.head_object(Bucket=self.bucket, Key=lock_key)
        except ClientError as exc:
            if self._not_found(exc):
                return True
            raise BackendUnavailable("S3 lock inspection failed") from exc
        except BotoCoreError as exc:
            raise BackendUnavailable("S3 lock inspection failed") from exc

        age = time.time() - head["LastModified"].timestamp()
        if age <= stale_seconds:
            return False

        # IfMatch prevents this node from deleting a lock that was replaced after
        # the HEAD request. Current S3 supports conditional DeleteObject.
        kwargs = {
            "Bucket": self.bucket,
            "Key": lock_key,
            "IfMatch": head["ETag"],
        }
        try:
            self.client.delete_object(**kwargs)
            return True
        except ClientError as exc:
            if self._not_found(exc) or self._precondition_failed(exc):
                return True
            raise BackendUnavailable("S3 stale lock removal failed") from exc
        except BotoCoreError as exc:
            raise BackendUnavailable("S3 stale lock removal failed") from exc

    def release_lock(self, key: str, owner: str) -> None:
        lock_key = self._lock_key(key)
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=lock_key)
            body = response["Body"]
            try:
                document = json.loads(body.read())
            finally:
                body.close()
            if document.get("owner") != owner:
                return
            etag = response.get("ETag")
            kwargs = {"Bucket": self.bucket, "Key": lock_key}
            if etag:
                kwargs["IfMatch"] = etag
            self.client.delete_object(**kwargs)
        except ClientError as exc:
            if not self._not_found(exc) and not self._precondition_failed(exc):
                raise BackendUnavailable("S3 lock release failed") from exc
        except BotoCoreError as exc:
            raise BackendUnavailable("S3 lock release failed") from exc
