"""Provider settings for Copilot SDK BYOK."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "templates"
    / "foundry-autopilot"
    / "__PKG__"
    / "model_provider.py"
)
spec = importlib.util.spec_from_file_location("model_provider", MODULE_PATH)
model_provider = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(model_provider)


class ProviderOptionsTests(unittest.TestCase):
    def test_azure_keeps_the_existing_responses_configuration(self) -> None:
        options = model_provider.build_provider_options(
            provider_type="azure",
            project_endpoint="https://example.services.ai.azure.com/api/projects/example",
            model_endpoint="",
            bearer_token="token",
        )

        self.assertEqual(options["type"], "azure")
        self.assertEqual(options["base_url"], "https://example.services.ai.azure.com/api/projects/example")
        self.assertEqual(options["wire_api"], "responses")
        self.assertEqual(options["bearer_token"], "token")

    def test_account_model_uses_the_configured_azure_origin(self) -> None:
        options = model_provider.build_provider_options(
            provider_type="azure",
            project_endpoint="https://example.services.ai.azure.com/api/projects/example",
            model_endpoint="https://example.services.ai.azure.com/",
            bearer_token="token",
        )
        self.assertEqual(options["base_url"], "https://example.services.ai.azure.com")
        self.assertEqual(options["wire_api"], "responses")

    def test_native_tools_use_the_same_account_even_without_a_model_override(self) -> None:
        project = "https://example.services.ai.azure.com/api/projects/example"
        self.assertEqual(model_provider.azure_account_origin(project), "https://example.services.ai.azure.com")

    def test_account_route_rejects_a_non_foundry_host(self) -> None:
        with self.assertRaisesRegex(ValueError, "Foundry account origin"):
            model_provider.build_provider_options(
                provider_type="azure",
                project_endpoint="https://example.services.ai.azure.com/api/projects/example",
                model_endpoint="https://example.com",
                bearer_token="token",
            )

    def test_anthropic_uses_foundry_endpoint_and_bearer_auth(self) -> None:
        options = model_provider.build_provider_options(
            provider_type="anthropic",
            project_endpoint="https://example.services.ai.azure.com/api/projects/example",
            model_endpoint="https://example.services.ai.azure.com/anthropic/",
            bearer_token="token",
        )

        self.assertEqual(options, {
            "type": "anthropic",
            "base_url": "https://example.services.ai.azure.com/anthropic",
            "bearer_token": "token",
        })

    def test_anthropic_requires_an_endpoint(self) -> None:
        with self.assertRaisesRegex(ValueError, "COPILOT_MODEL_ENDPOINT"):
            model_provider.build_provider_options(
                provider_type="anthropic",
                project_endpoint="https://example.services.ai.azure.com/api/projects/example",
                model_endpoint="",
                bearer_token="token",
            )

    def test_unknown_provider_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported COPILOT_MODEL_PROVIDER"):
            model_provider.build_provider_options(
                provider_type="unknown",
                project_endpoint="https://example.services.ai.azure.com/api/projects/example",
                model_endpoint="",
                bearer_token="token",
            )

    def test_tool_filters_exclude_host_file_and_shell_tools(self) -> None:
        filters = model_provider.build_tool_filters(["generate_image"])

        self.assertIn("builtin:skill", filters)
        self.assertIn("builtin:task_complete", filters)
        self.assertIn("mcp:*", filters)
        self.assertIn("custom:generate_image", filters)
        self.assertNotIn("builtin:*", filters)
        self.assertFalse(any(name in filters for name in (
            "builtin:bash", "builtin:edit", "builtin:write",
        )))

    def test_system_message_keeps_sdk_safety_sections(self) -> None:
        self.assertEqual(
            model_provider.build_system_message("agent instructions"),
            {"mode": "customize", "content": "agent instructions"},
        )


if __name__ == "__main__":
    unittest.main()
