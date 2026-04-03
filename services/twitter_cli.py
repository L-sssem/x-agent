"""Asynchronous wrapper for twitter-cli commands.

This module is focused on read/query operations through twitter-cli.
All subprocess calls are non-blocking and resilient to authentication failures
(e.g. expired cookies / 401 unauthorized).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

LOGGER: logging.Logger = logging.getLogger(__name__)
DEFAULT_TIMEOUT_SECONDS: float = 60.0
AUTH_ERROR_KEYWORDS: tuple[str, ...] = (
    "401",
    "unauthorized",
    "auth",
    "cookie",
    "login required",
    "not logged in",
)


class NotificationClientProtocol(Protocol):
    """Protocol for notification persistence (e.g. Supabase notifications table)."""

    async def create_notification(
        self,
        *,
        account_id: str,
        level: str,
        title: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Persist a notification record."""


class NoopNotificationClient:
    """Fallback notification client used when DB client is not wired yet."""

    async def create_notification(
        self,
        *,
        account_id: str,
        level: str,
        title: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        LOGGER.warning(
            "NOOP notification: account_id=%s level=%s title=%s message=%s metadata=%s",
            account_id,
            level,
            title,
            message,
            metadata,
        )


@dataclass(slots=True)
class CommandResult:
    """Structured output of a twitter-cli subprocess execution."""

    command: list[str]
    returncode: int
    stdout: str
    stderr: str


class TwitterCliError(Exception):
    """Base exception for twitter-cli wrapper."""


class TwitterCliAuthError(TwitterCliError):
    """Raised when a probable authentication/cookie error is detected."""


class TwitterCliClient:
    """Async client for invoking twitter-cli safely."""

    def __init__(
        self,
        *,
        binary: str = "twitter-cli",
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        notification_client: NotificationClientProtocol | None = None,
    ) -> None:
        self._binary: str = binary
        self._timeout_seconds: float = timeout_seconds
        self._notification_client: NotificationClientProtocol = (
            notification_client or NoopNotificationClient()
        )

    async def search_tweets(
        self,
        *,
        account_id: str,
        query: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search tweets via twitter-cli and return normalized JSON rows."""
        args: list[str] = ["search", "tweets", "--query", query, "--limit", str(limit), "--json"]
        data: Any = await self._run_json(account_id=account_id, args=args)
        return self._ensure_list_of_dict(data)

    async def get_user_by_username(
        self,
        *,
        account_id: str,
        username: str,
    ) -> dict[str, Any]:
        """Fetch user information by username."""
        args: list[str] = ["users", "show", "--username", username, "--json"]
        data: Any = await self._run_json(account_id=account_id, args=args)
        if isinstance(data, dict):
            return data
        raise TwitterCliError(f"Unexpected user payload type: {type(data)}")

    async def get_user_timeline(
        self,
        *,
        account_id: str,
        username: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Fetch a user's timeline."""
        args: list[str] = [
            "users",
            "timeline",
            "--username",
            username,
            "--limit",
            str(limit),
            "--json",
        ]
        data: Any = await self._run_json(account_id=account_id, args=args)
        return self._ensure_list_of_dict(data)

    async def _run_json(self, *, account_id: str, args: list[str]) -> Any:
        """Execute command and parse JSON output safely."""
        result: CommandResult | None = None
        try:
            result = await self._run(args=args)
            if self._is_auth_error(result=result):
                raise TwitterCliAuthError(self._auth_error_message(result=result))
            if result.returncode != 0:
                raise TwitterCliError(
                    f"twitter-cli failed with return code {result.returncode}: {result.stderr.strip()}"
                )
            if not result.stdout.strip():
                return []
            return json.loads(result.stdout)
        except TwitterCliAuthError as exc:
            await self._notify_auth_error(account_id=account_id, args=args, error=str(exc), result=result)
            LOGGER.warning("Authentication error handled for account=%s args=%s", account_id, args)
            return []
        except (TwitterCliError, json.JSONDecodeError, asyncio.TimeoutError) as exc:
            await self._notify_runtime_error(account_id=account_id, args=args, error=str(exc), result=result)
            LOGGER.exception("twitter-cli execution error handled for account=%s args=%s", account_id, args)
            return []

    async def _run(self, *, args: list[str]) -> CommandResult:
        """Run twitter-cli command asynchronously with timeout."""
        command: list[str] = [self._binary, *args]
        process: asyncio.subprocess.Process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes: bytes
        stderr_bytes: bytes
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(),
                timeout=self._timeout_seconds,
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise
        return CommandResult(
            command=command,
            returncode=process.returncode or 0,
            stdout=stdout_bytes.decode("utf-8", errors="replace"),
            stderr=stderr_bytes.decode("utf-8", errors="replace"),
        )

    def _is_auth_error(self, *, result: CommandResult) -> bool:
        """Detect authentication/cookie expiration errors from command output."""
        text: str = f"{result.stdout}\n{result.stderr}".lower()
        if result.returncode == 401:
            return True
        return any(keyword in text for keyword in AUTH_ERROR_KEYWORDS)

    def _auth_error_message(self, *, result: CommandResult) -> str:
        """Build concise auth error message."""
        return (
            "twitter-cli authentication failed (possible expired cookie). "
            f"stdout={result.stdout[:200]} stderr={result.stderr[:200]}"
        )

    async def _notify_auth_error(
        self,
        *,
        account_id: str,
        args: list[str],
        error: str,
        result: CommandResult | None,
    ) -> None:
        await self._notification_client.create_notification(
            account_id=account_id,
            level="error",
            title="twitter-cli auth error",
            message=error,
            metadata={
                "args": args,
                "returncode": result.returncode if result else None,
            },
        )

    async def _notify_runtime_error(
        self,
        *,
        account_id: str,
        args: list[str],
        error: str,
        result: CommandResult | None,
    ) -> None:
        await self._notification_client.create_notification(
            account_id=account_id,
            level="warning",
            title="twitter-cli runtime error",
            message=error,
            metadata={
                "args": args,
                "returncode": result.returncode if result else None,
            },
        )

    @staticmethod
    def _ensure_list_of_dict(payload: Any) -> list[dict[str, Any]]:
        """Normalize payload to list[dict] for convenience."""
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict):
            return [payload]
        return []
