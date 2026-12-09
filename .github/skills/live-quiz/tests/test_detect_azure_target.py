import importlib.util
import json
import subprocess
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/detect_azure_target.py"
SPEC = importlib.util.spec_from_file_location("detect_azure_target", SCRIPT)
subject = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(subject)


def result(payload):
    return subprocess.CompletedProcess(["az"], 0, json.dumps(payload), "")


class AzureTargetTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def runner(self, arguments, **_):
        self.calls.append(arguments)
        if arguments[1:3] == ["account", "show"]:
            return result({
                "id": "00000000-0000-0000-0000-000000000000",
                "tenantId": "11111111-2222-3333-4444-555555555555",
                "name": "Example Subscription",
                "state": "Enabled",
                "user": {"name": "operator@example.com", "type": "user"},
            })
        if arguments[1:3] == ["account", "list"]:
            return result([{
                "id": "00000000-0000-0000-0000-000000000000",
                "tenantId": "11111111-2222-3333-4444-555555555555",
                "name": "Example Subscription", "state": "Enabled",
            }])
        if arguments[1:3] == ["group", "list"]:
            return result([{"name": "rg-existing"}])
        raise AssertionError(arguments)

    def test_detects_matching_target_and_suggests_new_group(self):
        plan = subject.detect(
            az="az", slug="example-quiz", region="japaneast",
            expected_account="operator@example.com",
            expected_tenant="11111111-2222-3333-4444-555555555555",
            expected_subscription="00000000-0000-0000-0000-000000000000",
            resource_group=None, runner=self.runner,
        )
        self.assertTrue(plan["selectionMatches"])
        self.assertEqual(plan["resourceGroup"], "rg-example-quiz-japaneast-dev")
        self.assertFalse(plan["resourceGroupExists"])
        self.assertEqual(len(plan["subscriptionCandidates"]), 1)

    def test_rejects_account_mismatch_without_listing_groups(self):
        plan = subject.detect(
            az="az", slug="example-quiz", region="japaneast",
            expected_account="other@example.com",
            expected_tenant=None, expected_subscription=None,
            resource_group=None, runner=self.runner,
        )
        self.assertFalse(plan["selectionMatches"])
        self.assertIn("account", plan["mismatches"])
        self.assertFalse(any(call[1:3] == ["group", "list"] for call in self.calls))


if __name__ == "__main__":
    unittest.main()
