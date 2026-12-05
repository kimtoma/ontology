# SPDX-License-Identifier: MIT
"""Generic OpenAI-compatible chat provider (``ONTOLOGY_CHAT_PROVIDER=openai``).

Upstream sends ``openai/<model>`` (the prefix selects its ChatOpenAI client); the
passthrough strips that prefix, replaces the caller's ``Authorization`` with
``Bearer ONTOLOGY_OPENAI_API_KEY`` and forwards the JSON body (``response_format``
included) to ``ONTOLOGY_OPENAI_BASE_URL/chat/completions``. Works with OpenAI, NVIDIA
build.nvidia.com (``https://integrate.api.nvidia.com/v1``), vLLM, LM Studio and others.
The API key never appears in responses, logs or errors.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import Request

from ontology.config import Settings
from ontology.web.providers.base import ProviderStatus
from ontology.web.providers.passthrough import PassthroughProvider


def strip_router_prefix(model: str) -> str:
    return model.removeprefix("openai/")


class OpenAIProvider(PassthroughProvider):
    name = "openai"
    label = "the OpenAI-compatible endpoint"

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        chat_model: str | None = None,
        name: str | None = None,
    ) -> None:
        """The optional overrides make a second instance for another endpoint (the
        grade-routing ``internal`` model); without them it reads ``settings.openai_*``."""
        super().__init__(settings.openai_base_url if base_url is None else base_url, transport)
        self.settings = settings
        self._key = settings.openai_api_key if api_key is None else api_key
        self._chat_model = settings.openai_chat_model if chat_model is None else chat_model
        if name is not None:
            self.name = name

    def timeout_s(self) -> float:
        return self.settings.openai_timeout_s

    def payload(self, body: dict[str, Any]) -> dict[str, Any]:
        out = dict(body)
        if self.name == "internal":
            # the internal model's name is the endpoint's own (``openai/gpt-oss-120b`` is a
            # real vLLM name): it is sent exactly as configured, never prefix-stripped
            out["model"] = self._chat_model
            return out
        model = str(out.get("model") or "")
        # Upstream always sends one router prefix; a body without a model gets the
        # configured name as-is (it was never prefixed, so nothing is stripped).
        out["model"] = strip_router_prefix(model) if model else self._chat_model
        return out

    def headers(self, request: Request | None) -> dict[str, str]:
        out = super().headers(request)
        if self._key:
            out["authorization"] = f"Bearer {self._key}"
        return out

    def secrets(self) -> list[str]:
        return [self._key] if self._key else []

    def models(self) -> list[str]:
        return [self._chat_model] if self._chat_model else []

    def status(self, *, refresh: bool = False) -> ProviderStatus:
        if not self.base:
            return ProviderStatus(
                self.name,
                False,
                False,
                "ONTOLOGY_OPENAI_BASE_URL is not set",
                "set ONTOLOGY_OPENAI_BASE_URL in .env",
            )
        detail = f"{self.base} model {self._chat_model or '(unset)'}"
        return ProviderStatus(
            self.name,
            True,
            bool(self._key),
            detail,
            "" if self._key else "set ONTOLOGY_OPENAI_API_KEY in .env",
            self.models(),
        )
