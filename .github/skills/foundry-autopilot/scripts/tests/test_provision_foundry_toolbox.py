"""The runtime toolbox is an explicit initial-deploy prerequisite."""

import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

SCRIPT = Path(__file__).resolve().parents[1] / "provision_foundry_toolbox.py"
SPEC = importlib.util.spec_from_file_location("provision_foundry_toolbox", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


class FoundryToolboxTests(unittest.TestCase):
    def version(self, version="1", types=("code_interpreter", "web_search")):
        return SimpleNamespace(
            version=version,
            tools=[SimpleNamespace(type=tool_type) for tool_type in types],
        )

    def test_ready_version_has_the_exact_required_capabilities(self):
        self.assertTrue(MODULE.REQUIRED_TOOL_TYPES <= MODULE.tool_types(self.version()))
        self.assertFalse(MODULE.REQUIRED_TOOL_TYPES <= MODULE.tool_types(self.version(types=("web_search",))))

    def test_endpoint_is_bound_to_the_selected_project_and_default_toolbox(self):
        endpoint = MODULE.endpoint(
            "https://example.services.ai.azure.com/api/projects/sample", "sample-runtime-tools"
        )
        self.assertEqual(
            endpoint,
            "https://example.services.ai.azure.com/api/projects/sample/"
            "toolboxes/sample-runtime-tools/mcp?api-version=v1",
        )

    def test_get_current_uses_read_back_default_version(self):
        client = Mock()
        client.toolboxes.get.return_value = SimpleNamespace(default_version="3")
        client.toolboxes.get_version.return_value = self.version("3")
        current = MODULE.get_current(client, "sample-runtime-tools")
        self.assertEqual(current.version, "3")
        client.toolboxes.get_version.assert_called_once_with("sample-runtime-tools", "3")


if __name__ == "__main__":
    unittest.main()
