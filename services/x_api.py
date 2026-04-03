"""Async X API v2 wrapper for media upload + tweet posting."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

DEFAULT_TIMEOUT_SECONDS: float = 30.0
X_V2_BASE_URL: str = "https://api.x.com/2"
X_V1_UPLOAD_URL: str = "https://upload.twitter.com/1.1/media/upload.json"


class XApiError(Exception):
    """Raised when X API returns an unsuccessful response."""


class XApiClient:
    """Asynchronous wrapper for X API operations used by this project."""

    def __init__(
        self,
        *,
        bearer_token: str,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._timeout_seconds: float = timeout_seconds
        self._headers: dict[str, str] = {
            "Authorization": f"Bearer {bearer_token}",
            "Content-Type": "application/json",
        }

    async def post_tweet(self, *, text: str, media_ids: list[str] | None = None) -> dict[str, Any]:
        """Create a tweet using POST /2/tweets."""
        payload: dict[str, Any] = {"text": text}
        if media_ids:
            payload["media"] = {"media_ids": media_ids}

        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            response: httpx.Response = await client.post(
                f"{X_V2_BASE_URL}/tweets",
                headers=self._headers,
                content=json.dumps(payload),
            )

        self._raise_for_error(response=response)
        return response.json()

    async def upload_media(self, *, file_path: str) -> str:
        """Upload image/video media and return media_id_string.

        Note: this implementation supports simple upload endpoint, suitable for
        images and small media files. Chunked upload flow can be added later.
        """
        path: Path = Path(file_path)
        if not path.exists() or not path.is_file():
            raise XApiError(f"Media file not found: {file_path}")

        mime_type: str = self._guess_mime_type(path=path)
        file_bytes: bytes = path.read_bytes()

        upload_headers: dict[str, str] = {
            "Authorization": self._headers["Authorization"],
        }

        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            response: httpx.Response = await client.post(
                X_V1_UPLOAD_URL,
                headers=upload_headers,
                files={"media": (path.name, file_bytes, mime_type)},
            )

        self._raise_for_error(response=response)
        data: dict[str, Any] = response.json()
        media_id: str | None = data.get("media_id_string")
        if not media_id:
            raise XApiError(f"Upload succeeded but media_id_string missing: {data}")
        return media_id

    async def upload_media_and_post_tweet(self, *, text: str, file_paths: list[str]) -> dict[str, Any]:
        """Upload media files sequentially and post a tweet with media IDs."""
        media_ids: list[str] = []
        for file_path in file_paths:
            media_id: str = await self.upload_media(file_path=file_path)
            media_ids.append(media_id)
        return await self.post_tweet(text=text, media_ids=media_ids)

    @staticmethod
    def _guess_mime_type(*, path: Path) -> str:
        suffix: str = path.suffix.lower()
        if suffix in {".jpg", ".jpeg"}:
            return "image/jpeg"
        if suffix == ".png":
            return "image/png"
        if suffix == ".gif":
            return "image/gif"
        if suffix == ".mp4":
            return "video/mp4"
        return "application/octet-stream"

    @staticmethod
    def _raise_for_error(*, response: httpx.Response) -> None:
        if 200 <= response.status_code < 300:
            return
        raise XApiError(
            "X API request failed: "
            f"status={response.status_code} body={response.text[:500]}"
        )
