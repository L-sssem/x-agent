"""Async Supabase client wrapper for the X automation system.

This module exposes async/await friendly methods while internally using
supabase-py (sync client) wrapped with ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, TypedDict

from supabase import Client, create_client

DEFAULT_VALID_DAYS: int = 90
DEFAULT_NOTIFICATION_TITLE: str = "system-notification"
DEFAULT_SCHEDULE_STATUS_PENDING: str = "pending"
DEFAULT_SCHEDULE_STATUS_POSTED: str = "posted"


class AccountRecord(TypedDict, total=False):
    """accounts row."""

    id: str
    username: str
    display_name: str
    phase: str
    prohibited_rules: list[str]
    settings: dict[str, Any]
    is_active: bool


class ActionModelRecord(TypedDict, total=False):
    """ai_action_models row."""

    id: str
    action_name: str
    ai_provider: str
    ai_model: str
    is_active: bool


class KnowledgeRecord(TypedDict, total=False):
    """knowledge row."""

    id: str
    account_id: str | None
    scope: str
    confidence: str
    hypothesis: str
    verification_result: str | None
    last_validated_at: str
    success_count: int
    updated_at: str




class NotificationRecord(TypedDict, total=False):
    """notifications row for dashboard."""

    id: str
    account_id: str | None
    level: str
    title: str
    message: str
    is_read: bool
    created_at: str


class ScheduleRecord(TypedDict, total=False):
    """schedules row for dashboard list."""

    id: str
    account_id: str
    post_id: str
    status: str
    scheduled_at: str
    created_at: str

class PostInsertPayload(TypedDict, total=False):
    """Insert payload for posts table."""

    account_id: str
    content: str
    media_path: str | None
    is_checked: bool


class ScheduleWithPostRecord(TypedDict, total=False):
    """Combined view of schedule + post."""

    id: str
    account_id: str
    post_id: str
    scheduled_at: str
    status: str
    post: dict[str, Any]


@dataclass(slots=True)
class SupabaseConfig:
    """Runtime configuration for Supabase client construction."""

    url: str
    key: str


class SupabaseClient:
    """Async wrapper around supabase-py operations."""

    def __init__(self, *, config: SupabaseConfig | None = None) -> None:
        if config is None:
            config = self._load_config_from_env()
        self._config: SupabaseConfig = config
        self._client: Client = create_client(config.url, config.key)

    @staticmethod
    def _load_config_from_env() -> SupabaseConfig:
        url: str | None = os.getenv("SUPABASE_URL")
        key: str | None = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_ANON_KEY")
        if not url:
            raise ValueError("SUPABASE_URL is not set")
        if not key:
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY or SUPABASE_ANON_KEY is not set")
        return SupabaseConfig(url=url, key=key)

    async def get_active_accounts(self) -> list[AccountRecord]:
        """Return active account rows from accounts table."""

        def _query() -> list[dict[str, Any]]:
            response = (
                self._client.table("accounts")
                .select("id,username,display_name,phase,prohibited_rules,settings,is_active")
                .eq("is_active", True)
                .order("created_at", desc=False)
                .execute()
            )
            return list(response.data or [])

        rows: list[dict[str, Any]] = await asyncio.to_thread(_query)
        return [AccountRecord(**row) for row in rows]

    async def get_recent_notifications(self, *, limit: int = 20) -> list[NotificationRecord]:
        """Return recent notifications for dashboard home."""

        def _query() -> list[dict[str, Any]]:
            response = (
                self._client.table("notifications")
                .select("id,account_id,level,title,message,is_read,created_at")
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return list(response.data or [])

        rows: list[dict[str, Any]] = await asyncio.to_thread(_query)
        return [NotificationRecord(**row) for row in rows]

    async def get_schedules_for_date(self, *, target_date: date) -> list[ScheduleRecord]:
        """Return all schedules for UTC target_date."""
        start_utc: datetime = datetime.combine(target_date, time.min, tzinfo=timezone.utc)
        end_utc: datetime = start_utc + timedelta(days=1)

        def _query() -> list[dict[str, Any]]:
            response = (
                self._client.table("schedules")
                .select("id,account_id,post_id,status,scheduled_at,created_at")
                .gte("scheduled_at", start_utc.isoformat())
                .lt("scheduled_at", end_utc.isoformat())
                .order("scheduled_at", desc=False)
                .execute()
            )
            return list(response.data or [])

        rows: list[dict[str, Any]] = await asyncio.to_thread(_query)
        return [ScheduleRecord(**row) for row in rows]

    async def get_all_ai_action_models(self) -> list[ActionModelRecord]:
        """Return all active action model mappings."""

        def _query() -> list[dict[str, Any]]:
            response = (
                self._client.table("ai_action_models")
                .select("id,action_name,ai_provider,ai_model,is_active")
                .eq("is_active", True)
                .order("action_name", desc=False)
                .execute()
            )
            return list(response.data or [])

        rows: list[dict[str, Any]] = await asyncio.to_thread(_query)
        return [ActionModelRecord(**row) for row in rows]

    async def update_ai_action_model(self, *, action_id: str, ai_provider: str, ai_model: str) -> None:
        """Update provider/model selection for an ai_action_models row."""
        payload: dict[str, Any] = {
            "ai_provider": ai_provider,
            "ai_model": ai_model,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        def _update() -> None:
            self._client.table("ai_action_models").update(payload).eq("id", action_id).execute()

        await asyncio.to_thread(_update)

    async def get_ai_action_model(self, action_name: str) -> ActionModelRecord | None:
        """Return model assignment for a specific action_name."""

        def _query() -> list[dict[str, Any]]:
            response = (
                self._client.table("ai_action_models")
                .select("id,action_name,ai_provider,ai_model,is_active")
                .eq("action_name", action_name)
                .eq("is_active", True)
                .limit(1)
                .execute()
            )
            return list(response.data or [])

        rows: list[dict[str, Any]] = await asyncio.to_thread(_query)
        if not rows:
            return None
        return ActionModelRecord(**rows[0])

    async def get_valid_knowledge(self, account_id: str) -> list[KnowledgeRecord]:
        """Return high-confidence knowledge updated within last 90 days.

        Includes:
        - global scope (account_id is null)
        - specific scope for the provided account_id
        """

        cutoff: str = (datetime.now(timezone.utc) - timedelta(days=DEFAULT_VALID_DAYS)).isoformat()

        def _query() -> list[dict[str, Any]]:
            response = (
                self._client.table("knowledge")
                .select(
                    "id,account_id,scope,confidence,hypothesis,verification_result,last_validated_at,updated_at"
                )
                .eq("confidence", "high")
                .gte("updated_at", cutoff)
                .or_(f"account_id.is.null,and(scope.eq.specific,account_id.eq.{account_id})")
                .order("updated_at", desc=True)
                .execute()
            )
            return list(response.data or [])

        rows: list[dict[str, Any]] = await asyncio.to_thread(_query)
        return [KnowledgeRecord(**row) for row in rows]

    async def create_post_and_schedule(
        self,
        post_data: PostInsertPayload,
        scheduled_at: datetime,
    ) -> tuple[str, str]:
        """Insert post and schedule sequentially.

        Returns tuple: (post_id, schedule_id)
        """

        scheduled_iso: str = scheduled_at.astimezone(timezone.utc).isoformat()

        def _insert_post() -> dict[str, Any]:
            response = self._client.table("posts").insert(post_data).execute()
            if not response.data:
                raise RuntimeError("Failed to insert post")
            return dict(response.data[0])

        post_row: dict[str, Any] = await asyncio.to_thread(_insert_post)
        post_id: str = str(post_row["id"])
        account_id: str = str(post_row["account_id"])

        schedule_payload: dict[str, Any] = {
            "account_id": account_id,
            "post_id": post_id,
            "scheduled_at": scheduled_iso,
            "status": DEFAULT_SCHEDULE_STATUS_PENDING,
        }

        def _insert_schedule() -> dict[str, Any]:
            response = self._client.table("schedules").insert(schedule_payload).execute()
            if not response.data:
                raise RuntimeError("Failed to insert schedule")
            return dict(response.data[0])

        try:
            schedule_row: dict[str, Any] = await asyncio.to_thread(_insert_schedule)
        except Exception:
            await self._delete_post(post_id=post_id)
            raise

        return post_id, str(schedule_row["id"])

    async def get_due_schedules(self) -> list[ScheduleWithPostRecord]:
        """Fetch schedules whose time has passed and corresponding post rows."""

        now_iso: str = datetime.now(timezone.utc).isoformat()

        def _query_schedules() -> list[dict[str, Any]]:
            response = (
                self._client.table("schedules")
                .select("id,account_id,post_id,scheduled_at,status")
                .eq("status", DEFAULT_SCHEDULE_STATUS_PENDING)
                .lte("scheduled_at", now_iso)
                .order("scheduled_at", desc=False)
                .execute()
            )
            return list(response.data or [])

        schedule_rows: list[dict[str, Any]] = await asyncio.to_thread(_query_schedules)
        if not schedule_rows:
            return []

        post_ids: list[str] = [str(row["post_id"]) for row in schedule_rows]

        def _query_posts() -> list[dict[str, Any]]:
            response = (
                self._client.table("posts")
                .select("id,account_id,content,media_path,is_checked,is_posted,created_at,updated_at")
                .in_("id", post_ids)
                .eq("is_posted", False)
                .execute()
            )
            return list(response.data or [])

        posts: list[dict[str, Any]] = await asyncio.to_thread(_query_posts)
        post_by_id: dict[str, dict[str, Any]] = {str(post["id"]): post for post in posts}

        result: list[ScheduleWithPostRecord] = []
        for schedule in schedule_rows:
            schedule_post_id: str = str(schedule["post_id"])
            post: dict[str, Any] | None = post_by_id.get(schedule_post_id)
            if not post:
                continue
            result.append(
                ScheduleWithPostRecord(
                    id=str(schedule["id"]),
                    account_id=str(schedule["account_id"]),
                    post_id=schedule_post_id,
                    scheduled_at=str(schedule["scheduled_at"]),
                    status=str(schedule["status"]),
                    post=post,
                )
            )
        return result

    async def mark_post_as_posted(
        self,
        post_id: str,
        tweet_id: str,
        used_media_paths: list[str],
    ) -> None:
        """Mark post as posted and update related schedule status.

        Since current schema does not provide dedicated columns for external tweet id
        and used media path list, the media list is serialized into posts.media_path,
        and tweet_id is saved in notification metadata through log_notification when needed.
        """

        posted_at_iso: str = datetime.now(timezone.utc).isoformat()
        media_path_serialized: str | None = json.dumps(used_media_paths, ensure_ascii=False)

        def _update_post() -> None:
            (
                self._client.table("posts")
                .update(
                    {
                        "is_posted": True,
                        "posted_at": posted_at_iso,
                        "media_path": media_path_serialized,
                    }
                )
                .eq("id", post_id)
                .execute()
            )

        def _update_schedule() -> None:
            (
                self._client.table("schedules")
                .update({"status": DEFAULT_SCHEDULE_STATUS_POSTED, "executed_at": posted_at_iso})
                .eq("post_id", post_id)
                .execute()
            )

        await asyncio.to_thread(_update_post)
        await asyncio.to_thread(_update_schedule)

    async def log_notification(self, account_id: str, type: str, message: str) -> None:
        """Insert error/system notification to notifications table."""
        await self.create_notification(
            account_id=account_id,
            level=type,
            title=DEFAULT_NOTIFICATION_TITLE,
            message=message,
            metadata=None,
        )

    async def create_notification(
        self,
        *,
        account_id: str,
        level: str,
        title: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Compatibility API for services.twitter_cli.NotificationClientProtocol."""
        safe_level: str = level if level in {"info", "warning", "error"} else "warning"
        suffix: str = f"\nmetadata={json.dumps(metadata, ensure_ascii=False)}" if metadata else ""
        payload: dict[str, Any] = {
            "account_id": account_id,
            "level": safe_level,
            "title": title,
            "message": f"{message}{suffix}",
        }

        def _insert() -> None:
            self._client.table("notifications").insert(payload).execute()

        await asyncio.to_thread(_insert)


    async def get_knowledge_confidence_candidates(self) -> list[KnowledgeRecord]:
        """Fetch knowledge rows required for confidence promotion/demotion checks."""

        def _query() -> list[dict[str, Any]]:
            response = (
                self._client.table("knowledge")
                .select("id,confidence,last_validated_at,success_count,updated_at")
                .order("updated_at", desc=False)
                .execute()
            )
            return list(response.data or [])

        rows: list[dict[str, Any]] = await asyncio.to_thread(_query)
        return [KnowledgeRecord(**row) for row in rows]

    async def update_knowledge_confidence(self, *, knowledge_id: str, confidence: str) -> None:
        """Update confidence and updated_at timestamp for a knowledge row."""
        if confidence not in {"hypothesis", "mid", "high"}:
            raise ValueError(f"Unsupported confidence: {confidence}")

        payload: dict[str, Any] = {
            "confidence": confidence,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        def _update() -> None:
            self._client.table("knowledge").update(payload).eq("id", knowledge_id).execute()

        await asyncio.to_thread(_update)

    async def _delete_post(self, *, post_id: str) -> None:
        """Best-effort rollback helper for create_post_and_schedule."""

        def _delete() -> None:
            self._client.table("posts").delete().eq("id", post_id).execute()

        await asyncio.to_thread(_delete)
