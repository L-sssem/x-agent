"""Unified async AI provider client with dynamic model switching."""

from __future__ import annotations

import os
from typing import Literal

import httpx

DEFAULT_TIMEOUT_SECONDS: float = 60.0
DEFAULT_MAX_TOKENS: int = 1024
OUTPUT_CONSTRAINT_SUFFIX: str = "挨拶や説明は一切不要。指定したJSONフォーマットのみを直接出力せよ"
LOW_COST_MODEL_MAP: dict[str, str] = {
    "anthropic": "claude-3-5-haiku-latest",
    "openai": "gpt-4o-mini",
    "google": "gemini-1.5-flash",
}

ProviderName = Literal["anthropic", "openai", "google"]


class AIClientError(Exception):
    """Raised for AI provider call failures."""


class AIClient:
    """Common async text-generation client for multiple model providers."""

    def __init__(self, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._timeout_seconds: float = timeout_seconds
        self._anthropic_api_key: str | None = os.getenv("ANTHROPIC_API_KEY")
        self._openai_api_key: str | None = os.getenv("OPENAI_API_KEY")
        self._google_api_key: str | None = os.getenv("GOOGLE_API_KEY")

    async def generate_text(
        self,
        *,
        provider: ProviderName,
        model: str,
        prompt: str,
        system_prompt: str | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float = 0.2,
        enforce_format_only: bool = True,
    ) -> str:
        """Generate text from a selected provider/model pair."""
        final_system_prompt: str | None = self._build_system_prompt(
            system_prompt=system_prompt,
            enforce_format_only=enforce_format_only,
        )

        if provider == "anthropic":
            return await self._generate_anthropic(
                model=model,
                prompt=prompt,
                system_prompt=final_system_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        if provider == "openai":
            return await self._generate_openai(
                model=model,
                prompt=prompt,
                system_prompt=final_system_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        if provider == "google":
            return await self._generate_google(
                model=model,
                prompt=prompt,
                system_prompt=final_system_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        raise AIClientError(f"Unsupported provider: {provider}")

    async def summarize_search_results(
        self,
        *,
        provider: ProviderName,
        raw_results: str,
        language: str = "ja",
    ) -> str:
        """Pre-summarize large search result text with low-cost model in 3 lines."""
        low_cost_model: str = LOW_COST_MODEL_MAP[provider]
        prompt: str = (
            f"以下は検索結果の生データです。{language}で要点を3行に要約してください。\n\n"
            f"{raw_results}"
        )
        system_prompt: str = "重要情報のみ抽出し、冗長性を排除せよ。"
        return await self.generate_text(
            provider=provider,
            model=low_cost_model,
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=220,
            temperature=0.0,
            enforce_format_only=True,
        )

    def _build_system_prompt(self, *, system_prompt: str | None, enforce_format_only: bool) -> str | None:
        if system_prompt is None and not enforce_format_only:
            return None
        base: str = system_prompt or ""
        if enforce_format_only:
            return f"{base}\n\n{OUTPUT_CONSTRAINT_SUFFIX}".strip()
        return base

    async def _generate_openai(
        self,
        *,
        model: str,
        prompt: str,
        system_prompt: str | None,
        max_tokens: int,
        temperature: float,
    ) -> str:
        api_key: str = self._require_api_key(self._openai_api_key, env_name="OPENAI_API_KEY")
        headers: dict[str, str] = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, object] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            response: httpx.Response = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers=headers,
                json=payload,
            )
        self._raise_for_error(provider="openai", response=response)
        data: dict = response.json()
        return data["choices"][0]["message"]["content"].strip()

    async def _generate_anthropic(
        self,
        *,
        model: str,
        prompt: str,
        system_prompt: str | None,
        max_tokens: int,
        temperature: float,
    ) -> str:
        api_key: str = self._require_api_key(self._anthropic_api_key, env_name="ANTHROPIC_API_KEY")
        headers: dict[str, str] = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

        payload: dict[str, object] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system_prompt:
            payload["system"] = system_prompt

        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            response: httpx.Response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=payload,
            )
        self._raise_for_error(provider="anthropic", response=response)
        data: dict = response.json()
        content_blocks: list[dict] = data.get("content", [])
        text_parts: list[str] = [
            block.get("text", "") for block in content_blocks if isinstance(block, dict)
        ]
        return "\n".join(part for part in text_parts if part).strip()

    async def _generate_google(
        self,
        *,
        model: str,
        prompt: str,
        system_prompt: str | None,
        max_tokens: int,
        temperature: float,
    ) -> str:
        api_key: str = self._require_api_key(self._google_api_key, env_name="GOOGLE_API_KEY")
        endpoint: str = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )

        user_text: str = prompt
        if system_prompt:
            user_text = f"[System]\n{system_prompt}\n\n[User]\n{prompt}"

        payload: dict[str, object] = {
            "contents": [{"parts": [{"text": user_text}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }

        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            response: httpx.Response = await client.post(endpoint, json=payload)
        self._raise_for_error(provider="google", response=response)
        data: dict = response.json()
        candidates: list[dict] = data.get("candidates", [])
        if not candidates:
            raise AIClientError("google response has no candidates")
        parts: list[dict] = candidates[0].get("content", {}).get("parts", [])
        texts: list[str] = [part.get("text", "") for part in parts if isinstance(part, dict)]
        return "\n".join(text for text in texts if text).strip()

    @staticmethod
    def _require_api_key(value: str | None, *, env_name: str) -> str:
        if value:
            return value
        raise AIClientError(f"Missing API key: {env_name}")

    @staticmethod
    def _raise_for_error(*, provider: str, response: httpx.Response) -> None:
        if 200 <= response.status_code < 300:
            return
        raise AIClientError(
            f"{provider} API request failed: status={response.status_code} body={response.text[:500]}"
        )
