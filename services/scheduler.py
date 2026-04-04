"""Scheduler service orchestrating recurring async jobs for X automation."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from agents.account_agent import AccountAgent
from agents.pm_agent import PMAgent
from db.supabase_client import SupabaseClient
from services.twitter_cli import TwitterCliClient
from services.x_api import XApiClient

LOGGER: logging.Logger = logging.getLogger(__name__)

JOB_ID_POSTING_WATCHER: str = "posting_watcher"
JOB_ID_DAILY_QUEUE: str = "daily_queue"
JOB_ID_WEEKLY_REVIEW: str = "weekly_review"

DEFAULT_DAILY_CRON_HOUR: int = 6
DEFAULT_DAILY_CRON_MINUTE: int = 10
DEFAULT_WEEKLY_CRON_DAY_OF_WEEK: str = "mon"
DEFAULT_WEEKLY_CRON_HOUR: int = 7
DEFAULT_WEEKLY_CRON_MINUTE: int = 0
DEFAULT_QUEUE_POST_STAGGER_MINUTES: int = 20
LOW_MEDIA_WARNING_THRESHOLD: int = 3


@dataclass(slots=True)
class SchedulerDependencies:
    """Dependencies required by the scheduler jobs."""

    supabase_client: SupabaseClient
    x_api_client: XApiClient
    twitter_cli_client: TwitterCliClient
    account_agent: AccountAgent
    pm_agent: PMAgent


class AppScheduler:
    """APScheduler wrapper that registers and runs all periodic jobs."""

    def __init__(self, *, deps: SchedulerDependencies) -> None:
        self._deps: SchedulerDependencies = deps
        self._scheduler: AsyncIOScheduler = AsyncIOScheduler(timezone="UTC")

    def configure_jobs(self) -> None:
        """Register periodic jobs to AsyncIOScheduler."""
        self._scheduler.add_job(
            self.run_posting_watcher_job,
            trigger=IntervalTrigger(minutes=1),
            id=JOB_ID_POSTING_WATCHER,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        self._scheduler.add_job(
            self.run_daily_queue_job,
            trigger=CronTrigger(hour=DEFAULT_DAILY_CRON_HOUR, minute=DEFAULT_DAILY_CRON_MINUTE),
            id=JOB_ID_DAILY_QUEUE,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        self._scheduler.add_job(
            self.run_weekly_review_job,
            trigger=CronTrigger(
                day_of_week=DEFAULT_WEEKLY_CRON_DAY_OF_WEEK,
                hour=DEFAULT_WEEKLY_CRON_HOUR,
                minute=DEFAULT_WEEKLY_CRON_MINUTE,
            ),
            id=JOB_ID_WEEKLY_REVIEW,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )

    def start(self) -> None:
        """Start scheduler after jobs are configured."""
        if not self._scheduler.get_jobs():
            self.configure_jobs()
        self._scheduler.start()
        LOGGER.info("Scheduler started with %d jobs", len(self._scheduler.get_jobs()))

    async def shutdown(self) -> None:
        """Shutdown scheduler gracefully."""
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            await asyncio.sleep(0)

    async def run_posting_watcher_job(self) -> None:
        """1-minute job: publish due posts and move used media files."""
        try:
            due_items: list[dict[str, Any]] = await self._deps.supabase_client.get_due_schedules()
            for item in due_items:
                account_id: str = str(item.get("account_id", ""))
                post: dict[str, Any] = item.get("post") or {}
                post_id: str = str(post.get("id") or item.get("post_id") or "")
                post_text: str = str(post.get("content") or "").strip()

                if not account_id or not post_id or not post_text:
                    continue

                media_paths: list[str] = self._parse_media_paths(post.get("media_path"))
                tweet_result: dict[str, Any]
                if media_paths:
                    tweet_result = await self._deps.x_api_client.upload_media_and_post_tweet(
                        text=post_text,
                        file_paths=media_paths,
                    )
                else:
                    tweet_result = await self._deps.x_api_client.post_tweet(text=post_text)

                tweet_id: str = str((tweet_result.get("data") or {}).get("id") or "")
                await self._deps.supabase_client.mark_post_as_posted(
                    post_id=post_id,
                    tweet_id=tweet_id,
                    used_media_paths=media_paths,
                )
                await self._move_media_to_used(account_id=account_id, media_paths=media_paths)
                await self._notify_low_media_if_needed(account_id=account_id)
        except Exception as exc:
            LOGGER.exception("posting watcher job failed")
            await self._deps.supabase_client.log_notification(
                account_id="system",
                type="error",
                message=f"posting watcher failed: {exc}",
            )

    async def run_daily_queue_job(self) -> None:
        """Daily job: process each account in serial queue and register schedules."""
        try:
            accounts: list[dict[str, Any]] = await self._deps.supabase_client.get_active_accounts()
            if not accounts:
                return

            daily_reports: list[dict[str, Any]] = []
            queue_accounts: list[dict[str, Any]] = []

            for account in accounts:
                account_id: str = str(account.get("id") or "")
                if not account_id:
                    continue
                if str(account.get("phase") or "") == "shadowban_recovery":
                    await self._deps.supabase_client.create_notification(
                        account_id=account_id,
                        level="info",
                        title="daily queue skipped",
                        message="shadowban_recovery phaseのため日次処理をスキップしました",
                    )
                    continue

                username: str = str(account.get("username") or "")
                timeline: list[dict[str, Any]] = []
                if username:
                    timeline = await self._deps.twitter_cli_client.get_user_timeline(
                        account_id=account_id,
                        username=username,
                        limit=20,
                    )

                reflection: dict[str, Any] = await self._deps.account_agent.generate_daily_reflection(
                    account_id=account_id,
                    recent_tweets_data=timeline,
                )
                daily_reports.append(
                    {"account_id": account_id, "reflection": reflection, "timeline_count": len(timeline)}
                )
                queue_accounts.append(account)

            if not daily_reports:
                return

            pm_outputs: list[dict[str, Any]] = await self._deps.pm_agent.review_daily_reports(daily_reports)
            pm_by_account_id: dict[str, dict[str, Any]] = {
                str(item.get("account_id")): item for item in pm_outputs if item.get("account_id")
            }

            now_utc: datetime = datetime.now(timezone.utc)
            for index, account in enumerate(queue_accounts):
                account_id = str(account.get("id") or "")
                if not account_id:
                    continue
                instruction: str = str(
                    (pm_by_account_id.get(account_id) or {}).get(
                        "pm_instruction",
                        "前日高反応投稿の構成を再利用し、CTAを明確にして投稿する",
                    )
                )
                scheduled_at: datetime = now_utc + timedelta(
                    minutes=DEFAULT_QUEUE_POST_STAGGER_MINUTES * (index + 1)
                )
                await self._deps.account_agent.generate_daily_post(
                    account_id=account_id,
                    pm_instruction=instruction,
                    scheduled_at=scheduled_at,
                )
                await asyncio.sleep(0)
        except Exception as exc:
            LOGGER.exception("daily queue job failed")
            await self._deps.supabase_client.log_notification(
                account_id="system",
                type="error",
                message=f"daily queue job failed: {exc}",
            )

    async def run_weekly_review_job(self) -> None:
        """Weekly job: update knowledge confidence and store summary notification."""
        try:
            result: dict[str, Any] = await self._deps.pm_agent.update_knowledge_confidence()
            await self._deps.supabase_client.create_notification(
                account_id="system",
                level="info",
                title="weekly review completed",
                message="週次ナレッジ確度更新を実行しました",
                metadata=result,
            )
        except Exception as exc:
            LOGGER.exception("weekly review job failed")
            await self._deps.supabase_client.log_notification(
                account_id="system",
                type="error",
                message=f"weekly review job failed: {exc}",
            )

    @staticmethod
    def _parse_media_paths(raw_media_path: Any) -> list[str]:
        if raw_media_path is None:
            return []
        if isinstance(raw_media_path, list):
            return [str(path) for path in raw_media_path if str(path)]
        if isinstance(raw_media_path, str):
            media_text: str = raw_media_path.strip()
            if not media_text:
                return []
            try:
                data: Any = json.loads(media_text)
                if isinstance(data, list):
                    return [str(path) for path in data if str(path)]
            except json.JSONDecodeError:
                return [media_text]
            return []
        return []

    async def _move_media_to_used(self, *, account_id: str, media_paths: list[str]) -> None:
        if not media_paths:
            return

        used_dir: Path = Path("media") / account_id / "used"
        used_dir.mkdir(parents=True, exist_ok=True)

        for media_path in media_paths:
            source_path: Path = Path(media_path)
            if not source_path.exists():
                continue
            destination_path: Path = used_dir / source_path.name
            await asyncio.to_thread(shutil.move, source_path.as_posix(), destination_path.as_posix())

    async def _notify_low_media_if_needed(self, *, account_id: str) -> None:
        images_dir: Path = Path("media") / account_id / "images"
        if not images_dir.exists():
            return

        remaining_images: list[Path] = [path for path in images_dir.iterdir() if path.is_file()]
        if len(remaining_images) <= LOW_MEDIA_WARNING_THRESHOLD:
            await self._deps.supabase_client.create_notification(
                account_id=account_id,
                level="warning",
                title="low media warning",
                message=f"未使用画像が残り{len(remaining_images)}枚です。補充してください。",
                metadata={"remaining_images": len(remaining_images)},
            )


def create_scheduler_from_env() -> AppScheduler:
    """Factory function to build scheduler and its dependencies from environment."""
    bearer_token: str | None = os.getenv("X_BEARER_TOKEN")
    if not bearer_token:
        raise ValueError("X_BEARER_TOKEN is not set")

    supabase_client = SupabaseClient()
    x_api_client = XApiClient(bearer_token=bearer_token)
    twitter_cli_client = TwitterCliClient(notification_client=supabase_client)
    from agents.ai_client import AIClient

    ai_client = AIClient()
    account_agent = AccountAgent(ai_client=ai_client, supabase_client=supabase_client)
    pm_agent = PMAgent(ai_client=ai_client, supabase_client=supabase_client)

    deps = SchedulerDependencies(
        supabase_client=supabase_client,
        x_api_client=x_api_client,
        twitter_cli_client=twitter_cli_client,
        account_agent=account_agent,
        pm_agent=pm_agent,
    )
    return AppScheduler(deps=deps)
