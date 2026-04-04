"""Account-level autonomous agent logic."""

from __future__ import annotations

import json
import random
from datetime import datetime
from pathlib import Path
from typing import Any

from agents.ai_client import AIClient, AIClientError
from db.supabase_client import PostInsertPayload, SupabaseClient

DEFAULT_ACTION_NAME_REFLECTION: str = "generate_daily_reflection"
DEFAULT_ACTION_NAME_POST: str = "generate_daily_post"
DEFAULT_FALLBACK_PROVIDER: str = "openai"
DEFAULT_FALLBACK_MODEL: str = "gpt-4o-mini"
DEFAULT_MAX_MEDIA_PER_POST: int = 2
SUPPORTED_IMAGE_EXTENSIONS: tuple[str, ...] = (".jpg", ".jpeg", ".png", ".webp")

REFLECTION_SYSTEM_PROMPT: str = (
    "あなたはX運用の分析官。与えられた直近実績データのみを根拠に反省と仮説を作成する。"
)
REFLECTION_USER_PROMPT_TEMPLATE: str = """
account_id: {account_id}
recent_tweets_data(JSON):
{recent_tweets_data_json}

以下のJSONスキーマで必ず出力せよ。
{{
  "account_id": "string",
  "summary": "string",
  "why_worked": ["string"],
  "why_failed": ["string"],
  "next_hypotheses": ["string"],
  "priority_action": "string"
}}
""".strip()

POST_SYSTEM_PROMPT: str = (
    "あなたはXアカウント運用担当。PM指示とナレッジのみを使って投稿案を作る。"
)
POST_USER_PROMPT_TEMPLATE: str = """
account_id: {account_id}
scheduled_at(ISO8601): {scheduled_at}
pm_instruction:
{pm_instruction}
valid_knowledge(JSON):
{knowledge_json}

以下のJSONスキーマで必ず出力せよ。
{{
  "account_id": "string",
  "post_text": "string",
  "intent": "string",
  "used_knowledge_ids": ["string"]
}}
""".strip()


class AccountAgent:
    """Per-account generation and scheduling agent."""

    def __init__(self, *, ai_client: AIClient, supabase_client: SupabaseClient) -> None:
        self._ai_client: AIClient = ai_client
        self._supabase_client: SupabaseClient = supabase_client

    async def generate_daily_reflection(
        self,
        account_id: str,
        recent_tweets_data: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Generate daily reflection JSON from recent tweet performance data."""
        provider, model = await self._resolve_action_model(action_name=DEFAULT_ACTION_NAME_REFLECTION)
        prompt: str = REFLECTION_USER_PROMPT_TEMPLATE.format(
            account_id=account_id,
            recent_tweets_data_json=json.dumps(recent_tweets_data, ensure_ascii=False),
        )

        try:
            raw: str = await self._ai_client.generate_text(
                provider=provider,
                model=model,
                system_prompt=REFLECTION_SYSTEM_PROMPT,
                prompt=prompt,
                temperature=0.1,
                max_tokens=900,
                enforce_format_only=True,
            )
            parsed: dict[str, Any] = self._safe_parse_json_object(raw)
            parsed.setdefault("account_id", account_id)
            return parsed
        except (AIClientError, ValueError, KeyError, TypeError) as exc:
            await self._supabase_client.log_notification(
                account_id=account_id,
                type="error",
                message=f"daily reflection generation failed: {exc}",
            )
            return {
                "account_id": account_id,
                "summary": "AI反省生成に失敗したため、前日投稿の高エンゲージと低エンゲージ比較を手動確認する。",
                "why_worked": [],
                "why_failed": [],
                "next_hypotheses": [],
                "priority_action": "次回実行時に再生成",
            }

    async def generate_daily_post(
        self,
        account_id: str,
        pm_instruction: str,
        scheduled_at: datetime,
    ) -> dict[str, Any]:
        """Generate post text from PM instruction + knowledge, then register schedule."""
        provider, model = await self._resolve_action_model(action_name=DEFAULT_ACTION_NAME_POST)
        valid_knowledge: list[dict[str, Any]] = await self._supabase_client.get_valid_knowledge(account_id)

        prompt: str = POST_USER_PROMPT_TEMPLATE.format(
            account_id=account_id,
            scheduled_at=scheduled_at.isoformat(),
            pm_instruction=pm_instruction,
            knowledge_json=json.dumps(valid_knowledge, ensure_ascii=False),
        )

        try:
            raw: str = await self._ai_client.generate_text(
                provider=provider,
                model=model,
                system_prompt=POST_SYSTEM_PROMPT,
                prompt=prompt,
                temperature=0.3,
                max_tokens=1000,
                enforce_format_only=True,
            )
            payload: dict[str, Any] = self._safe_parse_json_object(raw)
            post_text: str = str(payload["post_text"]).strip()
            if not post_text:
                raise ValueError("post_text is empty")

            selected_media_paths: list[str] = self._select_media_paths(account_id=account_id)
            post_data: PostInsertPayload = PostInsertPayload(
                account_id=account_id,
                content=post_text,
                media_path=json.dumps(selected_media_paths, ensure_ascii=False)
                if selected_media_paths
                else None,
                is_checked=False,
            )
            post_id, schedule_id = await self._supabase_client.create_post_and_schedule(
                post_data=post_data,
                scheduled_at=scheduled_at,
            )
            return {
                "post_id": post_id,
                "schedule_id": schedule_id,
                "account_id": account_id,
                "post_text": post_text,
                "media_paths": selected_media_paths,
                "used_knowledge_ids": payload.get("used_knowledge_ids", []),
            }
        except (AIClientError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            await self._supabase_client.log_notification(
                account_id=account_id,
                type="error",
                message=f"daily post generation/scheduling failed: {exc}",
            )
            raise

    async def _resolve_action_model(self, *, action_name: str) -> tuple[str, str]:
        action_model: dict[str, Any] | None = await self._supabase_client.get_ai_action_model(action_name)
        if not action_model:
            return DEFAULT_FALLBACK_PROVIDER, DEFAULT_FALLBACK_MODEL

        provider: str = str(action_model.get("ai_provider") or DEFAULT_FALLBACK_PROVIDER)
        model: str = str(action_model.get("ai_model") or DEFAULT_FALLBACK_MODEL)
        return provider, model

    def _select_media_paths(self, *, account_id: str, max_media_count: int = DEFAULT_MAX_MEDIA_PER_POST) -> list[str]:
        images_dir: Path = Path("media") / account_id / "images"
        if not images_dir.exists():
            return []

        files: list[Path] = [
            path
            for path in images_dir.iterdir()
            if path.is_file() and path.suffix.lower() in SUPPORTED_IMAGE_EXTENSIONS
        ]
        if not files:
            return []

        if len(files) <= 3:
            # fire-and-forget notification is not possible in sync method; caller handles DB logging elsewhere.
            pass

        random.shuffle(files)
        selected_count: int = random.randint(1, min(max_media_count, len(files)))
        return [str(path.as_posix()) for path in files[:selected_count]]

    @staticmethod
    def _safe_parse_json_object(raw_text: str) -> dict[str, Any]:
        normalized: str = raw_text.strip()
        if normalized.startswith("```"):
            normalized = normalized.strip("`")
            if normalized.lower().startswith("json"):
                normalized = normalized[4:].strip()

        try:
            data: Any = json.loads(normalized)
        except json.JSONDecodeError:
            start: int = normalized.find("{")
            end: int = normalized.rfind("}")
            if start == -1 or end == -1 or start >= end:
                raise ValueError("No JSON object found in AI response")
            data = json.loads(normalized[start : end + 1])

        if not isinstance(data, dict):
            raise ValueError("AI response JSON is not an object")
        return data
