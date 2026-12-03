"""Provider settings for Copilot SDK BYOK deployments."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

SAFE_BUILTIN_TOOLS = ("skill", "task_complete")


def azure_account_origin(project_endpoint: str, model_endpoint: str = "") -> str:
    parts = urlsplit((model_endpoint or project_endpoint).strip().rstrip("/"))
    if (parts.scheme != "https" or (model_endpoint and parts.path) or parts.query or parts.fragment
            or not re.fullmatch(r"[a-z0-9-]+\.(?:services\.ai|openai)\.azure\.com", parts.netloc, re.I)):
        raise ValueError("The Azure Responses tools require an HTTPS Foundry account origin.")
    return f"https://{parts.netloc}"


def build_provider_options(
    *,
    provider_type: str,
    project_endpoint: str,
    model_endpoint: str,
    bearer_token: str,
) -> dict[str, str]:
    provider = provider_type.strip().lower()
    if provider == "azure":
        return {
            "type": "azure",
            "base_url": azure_account_origin(project_endpoint, model_endpoint) if model_endpoint else project_endpoint,
            "wire_api": "responses",
            "bearer_token": bearer_token,
        }
    if provider == "anthropic":
        endpoint = model_endpoint.strip().rstrip("/")
        if not endpoint:
            raise ValueError("COPILOT_MODEL_ENDPOINT is required for the Anthropic provider")
        return {
            "type": "anthropic",
            "base_url": endpoint,
            "bearer_token": bearer_token,
        }
    raise ValueError(f"Unsupported COPILOT_MODEL_PROVIDER: {provider_type}")


def build_tool_filters(custom_tool_names: list[str]) -> list[str]:
    filters = [f"builtin:{name}" for name in SAFE_BUILTIN_TOOLS]
    filters.append("mcp:*")
    filters.extend(f"custom:{name}" for name in custom_tool_names if name)
    return filters


def build_system_message(instructions: str) -> dict[str, str]:
    return {"mode": "customize", "content": instructions}
