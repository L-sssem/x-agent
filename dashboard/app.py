"""FastAPI dashboard for human monitoring and configuration."""

from __future__ import annotations

from datetime import date
from typing import Any, TypedDict

from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from db.supabase_client import SupabaseClient

PROVIDER_OPTIONS: tuple[str, ...] = ("openai", "anthropic", "google", "xai", "other")


class NotificationRecord(TypedDict, total=False):
    """Dashboard-facing notification row."""

    id: str
    account_id: str | None
    level: str
    title: str
    message: str
    is_read: bool
    created_at: str


class ScheduleRecord(TypedDict, total=False):
    """Dashboard-facing schedule row."""

    id: str
    account_id: str
    post_id: str
    status: str
    scheduled_at: str
    created_at: str


app: FastAPI = FastAPI(title="X Automation Dashboard")
templates: Jinja2Templates = Jinja2Templates(directory="dashboard/templates")


async def _get_supabase_client() -> SupabaseClient:
    return SupabaseClient()


@app.get("/")
async def index(request: Request) -> Any:
    """Render dashboard home with recent notifications and today's schedules."""
    client: SupabaseClient = await _get_supabase_client()
    notifications: list[NotificationRecord] = await client.get_recent_notifications(limit=20)
    todays_schedules: list[ScheduleRecord] = await client.get_schedules_for_date(target_date=date.today())
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "notifications": notifications,
            "schedules": todays_schedules,
            "page_title": "Dashboard",
        },
    )


@app.get("/accounts")
async def accounts(request: Request) -> Any:
    """Render active accounts list and current phase/status."""
    client: SupabaseClient = await _get_supabase_client()
    account_rows: list[dict[str, Any]] = await client.get_active_accounts()
    return templates.TemplateResponse(
        "accounts.html",
        {
            "request": request,
            "accounts": account_rows,
            "page_title": "Accounts",
        },
    )


@app.get("/settings")
async def settings(request: Request) -> Any:
    """Render AI model settings list."""
    client: SupabaseClient = await _get_supabase_client()
    action_models: list[dict[str, Any]] = await client.get_all_ai_action_models()
    return templates.TemplateResponse(
        "settings.html",
        {
            "request": request,
            "action_models": action_models,
            "provider_options": PROVIDER_OPTIONS,
            "page_title": "Settings",
        },
    )


@app.post("/settings/update")
async def update_settings(
    action_ids: list[str] = Form(...),
    providers: list[str] = Form(...),
    models: list[str] = Form(...),
) -> RedirectResponse:
    """Apply submitted AI action model settings."""
    rows: list[tuple[str, str, str]] = list(zip(action_ids, providers, models, strict=False))
    client: SupabaseClient = await _get_supabase_client()
    for action_id, provider, model_name in rows:
        await client.update_ai_action_model(
            action_id=action_id,
            ai_provider=provider.strip() or "other",
            ai_model=model_name.strip(),
        )
    return RedirectResponse(url="/settings", status_code=303)


__all__: list[str] = ["app"]
