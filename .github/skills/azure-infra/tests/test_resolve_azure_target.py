import importlib.util
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "resolve_azure_target.py"
SPEC = importlib.util.spec_from_file_location("resolve_azure_target", SCRIPT)
assert SPEC and SPEC.loader
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class AzureTargetTests(unittest.TestCase):
    def account(self, subscription_id: str, tenant_id: str, state: str = "Enabled"):
        return {
            "id": subscription_id,
            "tenantId": tenant_id,
            "state": state,
            "name": "approved",
            "isDefault": False,
        }

    def test_selects_only_enabled_subscription_in_target_tenant(self):
        rows = [
            self.account("other", "another-tenant"),
            self.account("disabled", "target", "Disabled"),
            self.account("approved", "target"),
        ]
        chosen = module.choose_subscription(rows, "target", None)
        self.assertEqual(chosen["id"], "approved")

    def test_explicit_subscription_cannot_cross_tenant(self):
        rows = [self.account("other-subscription", "another-tenant")]
        with self.assertRaisesRegex(module.TargetResolutionError, "same|cross-tenant"):
            module.choose_subscription(rows, "target", "other-subscription")

    def test_multiple_target_subscriptions_require_id(self):
        rows = [self.account("one", "target"), self.account("two", "target")]
        with self.assertRaisesRegex(module.TargetResolutionError, "Multiple"):
            module.choose_subscription(rows, "target", None)

    @patch.object(module, "authenticate_target_tenant")
    @patch.object(module, "list_subscriptions")
    def test_login_is_only_attempted_when_explicitly_approved(self, accounts, authenticate):
        accounts.return_value = []
        with self.assertRaises(module.TargetResolutionError):
            module.resolve(
                tenant_id="target",
                subscription_id=None,
                authenticate=False,
                select=False,
            )
        authenticate.assert_not_called()

    def test_default_edge_login_restores_broker_setting(self):
        runner = Mock()
        with (
            patch.object(module, "_config_broker_setting", return_value="true"),
            patch.object(module, "_run", runner),
            patch.object(module, "list_subscriptions", return_value=[]),
            patch.object(module, "_set_broker_setting") as restore,
            patch.object(module.os, "name", "nt"),
        ):
            module.authenticate_target_tenant("target-tenant")
        commands = [call.args[0] for call in runner.call_args_list]
        self.assertTrue(any("core.enable_broker_on_windows=false" in command for command in commands))
        self.assertTrue(any("login" in command for command in commands))
        restore.assert_called_once_with("true")

    def test_broker_setting_reads_current_azure_cli_object_shape(self):
        result = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "name": "enable_broker_on_windows",
                    "value": "true",
                    "source": "config",
                }
            ),
            stderr="",
        )
        with (
            patch.object(module, "_run", return_value=result),
            patch.object(module, "_az_executable", return_value="az"),
        ):
            self.assertEqual(module._config_broker_setting(), "true")

    @patch.object(module, "authenticate_target_tenant")
    @patch.object(module, "list_subscriptions")
    def test_cached_tenant_errors_do_not_trigger_unneeded_login(self, accounts, authenticate):
        accounts.return_value = [
            self.account("one", "target"),
            self.account("two", "target"),
        ]
        with self.assertRaisesRegex(module.TargetResolutionError, "Multiple"):
            module.resolve(
                tenant_id="target",
                subscription_id=None,
                authenticate=True,
                select=False,
            )
        authenticate.assert_not_called()

    @patch.object(module, "active_account")
    @patch.object(module, "list_subscriptions")
    def test_read_only_resolution_reports_active_target_mismatch(self, accounts, active):
        approved = self.account("approved", "target")
        other = self.account("other", "another-tenant")
        accounts.return_value = [approved]
        active.return_value = other
        result = module.resolve(
            tenant_id="target",
            subscription_id="approved",
            authenticate=False,
            select=False,
        )
        self.assertFalse(result["activeMatchesTarget"])


if __name__ == "__main__":
    unittest.main()
