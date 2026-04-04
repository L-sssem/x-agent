"""Portfolio-level PM agent logic."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from agents.ai_client import AIClient, AIClientError
from db.supabase_client import SupabaseClient

DEFAULT_ACTION_NAME_REVIEW: str = "review_daily_reports"
DEFAULT_FALLBACK_PROVIDER: str = "openai"
DEFAULT_FALLBACK_MODEL: str = "gpt-4o-mini"

REVIEW_SYSTEM_PROMPT: str = (
    "あなたは複数Xアカウントを統括するPM。各アカウント向けに具体的かつ短い当日施策を返す。"
)
REVIEW_USER_PROMPT_TEMPLATE: str = """
daily_reports(JSON):
{daily_reports_json}

必ずJSON配列のみを返すこと。各要素は以下:
{{
  "account_id": "string",
  "pm_instruction": "string",
  "priority": "high|mid|low",
  "kpi_focus": ["string"]
}}
""".strip()


class PMAgent:
    """Top-level strategy agent coordinating account-level actions."""

    def __init__(self, *, ai_client: AIClient, supabase_client: SupabaseClient) -> None:
        self._ai_client: AIClient = ai_client
        self._supabase_client: SupabaseClient = supabase_client

    async def review_daily_reports(self, daily_reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Aggregate account reports and generate per-account PM instructions."""
        provider, model = await self._resolve_action_model(action_name=DEFAULT_ACTION_NAME_REVIEW)
        prompt: str = REVIEW_USER_PROMPT_TEMPLATE.format(
            daily_reports_json=json.dumps(daily_reports, ensure_ascii=False)
        )

        try:
            raw: str = await self._ai_client.generate_text(
                provider=provider,
                model=model,
                system_prompt=REVIEW_SYSTEM_PROMPT,
                prompt=prompt,
                temperature=0.1,
                max_tokens=1200,
                enforce_format_only=True,
            )
            parsed: list[dict[str, Any]] = self._safe_parse_json_array(raw)
            return parsed
        except (AIClientError, ValueError, TypeError) as exc:
            fallback: list[dict[str, Any]] = []
            for report in daily_reports:
                account_id: str = str(report.get("account_id", "unknown"))
                await self._supabase_client.log_notification(
                    account_id=account_id,
                    type="error",
                    message=f"pm review generation failed: {exc}",
                )
                fallback.append(
                    {
                        "account_id": account_id,
                        "pm_instruction": "前日高反応投稿の文体と冒頭フックを再利用し、CTAを1つに絞る",
                        "priority": "high",
                        "kpi_focus": ["engagement_rate", "reply_rate"],
                    }
                )
            return fallback

    async def update_knowledge_confidence(self) -> dict[str, int]:
        """Promote/demote knowledge confidence based on recent success counts.

        Rule (simple deterministic implementation):
        - hypothesis -> mid: success_count >= 2
        - mid -> high: success_count >= 4
        - high/mid/hypothesis -> hypothesis if not validated for >= 90 days
        """
        rows: list[dict[str, Any]] = await self._supabase_client.get_knowledge_confidence_candidates()
        now_utc: datetime = datetime.now(timezone.utc)
        promotions: int = 0
        demotions: int = 0

        for row in rows:
            knowledge_id: str = str(row.get("id", ""))
            current: str = str(row.get("confidence", "hypothesis"))
            success_count: int = int(row.get("success_count") or 0)
            validated_at_raw: str | None = row.get("last_validated_at")

            next_confidence: str = current
            if validated_at_raw:
                try:
                    validated_at: datetime = datetime.fromisoformat(validated_at_raw.replace("Z", "+00:00"))
                    if now_utc - validated_at >= timedelta(days=90):
                        next_confidence = "hypothesis"
                except ValueError:
                    next_confidence = "hypothesis"

            if next_confidence == current:
                if current == "hypothesis" and success_count >= 2:
                    next_confidence = "mid"
                elif current == "mid" and success_count >= 4:
                    next_confidence = "high"

            if knowledge_id and next_confidence != current:
                await self._supabase_client.update_knowledge_confidence(
                    knowledge_id=knowledge_id,
                    confidence=next_confidence,
                )
                if next_confidence == "hypothesis" and current in {"mid", "high"}:
                    demotions += 1
                else:
                    promotions += 1

        return {
            "total_checked": len(rows),
            "promotions": promotions,
            "demotions": demotions,
            "confidence_distribution_after": dict(
                Counter(str(row.get("confidence", "hypothesis")) for row in rows)
            ),
        }

    async def _resolve_action_model(self, *, action_name: str) -> tuple[str, str]:
        action_model: dict[str, Any] | None = await self._supabase_client.get_ai_action_model(action_name)
        if not action_model:
            return DEFAULT_FALLBACK_PROVIDER, DEFAULT_FALLBACK_MODEL

        provider: str = str(action_model.get("ai_provider") or DEFAULT_FALLBACK_PROVIDER)
        model: str = str(action_model.get("ai_model") or DEFAULT_FALLBACK_MODEL)
        return provider, model

    @staticmethod
    def _safe_parse_json_array(raw_text: str) -> list[dict[str, Any]]:
        normalized: str = raw_text.strip()
        if normalized.startswith("```"):
            normalized = normalized.strip("`")
            if normalized.lower().startswith("json"):
                normalized = normalized[4:].strip()

        try:
            data: Any = json.loads(normalized)
        except json.JSONDecodeError:
            start: int = normalized.find("[")
            end: int = normalized.rfind("]")
            if start == -1 or end == -1 or start >= end:
                raise ValueError("No JSON array found in AI response")
            data = json.loads(normalized[start : end + 1])

        if not isinstance(data, list):
            raise ValueError("AI response JSON is not an array")

        result: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                raise ValueError("AI response JSON array contains non-object item")
            result.append(item)
        return result
