import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "deploy_app_service_zip.py"
SPEC = importlib.util.spec_from_file_location("deploy_app_service_zip", SCRIPT)
assert SPEC and SPEC.loader
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class AppServiceDeployTests(unittest.TestCase):
    def test_new_deployments_exclude_previous_and_temp_records(self):
        rows = [
            {"id": "new", "complete": False},
            {"id": "temp-123", "complete": False},
            {"id": "old", "complete": True},
        ]
        self.assertEqual(
            [row["id"] for row in module.new_deployments(rows, {"old"})],
            ["new"],
        )

    def test_unknown_cli_result_adopts_observed_deployment_without_retry(self):
        submit = Mock(side_effect=module.DeploymentError("HTTP 502"))
        read = Mock(return_value=[{"id": "observed", "complete": False}])
        deployment = module.submit_once_or_adopt(
            known_ids={"old"},
            submit=submit,
            read=read,
        )
        self.assertEqual(deployment["id"], "observed")
        submit.assert_called_once()
        read.assert_called_once()

    def test_unknown_cli_result_without_deployment_stops(self):
        submit = Mock(side_effect=module.DeploymentError("timeout"))
        with self.assertRaises(module.AmbiguousDeploymentError):
            module.submit_once_or_adopt(
                known_ids={"old"},
                submit=submit,
                read=Mock(return_value=[{"id": "old", "complete": True}]),
            )
        submit.assert_called_once()

    def test_multiple_new_deployments_are_ambiguous(self):
        with self.assertRaises(module.AmbiguousDeploymentError):
            module.submit_once_or_adopt(
                known_ids={"old"},
                submit=Mock(),
                read=Mock(
                    return_value=[
                        {"id": "new-1", "complete": False},
                        {"id": "new-2", "complete": False},
                    ]
                ),
            )

    def test_plan_hash_changes_with_artifact_hash(self):
        base = {"artifact": {"sha256": "one"}, "target": {"tenantId": "target"}}
        changed = {"artifact": {"sha256": "two"}, "target": {"tenantId": "target"}}
        self.assertNotEqual(module.canonical_hash(base), module.canonical_hash(changed))

    def test_valid_zip_is_required_before_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            invalid = Path(temporary) / "artifact.zip"
            invalid.write_text("not-a-zip", encoding="utf-8")
            with self.assertRaises(module.DeploymentError):
                args = Mock(
                    zip=str(invalid),
                    tenant_id="tenant",
                    subscription_id="subscription",
                    resource_group="rg",
                    app_name="app",
                    health_path="/healthz",
                    health_status=200,
                    protected_path="",
                    protected_method="POST",
                    protected_status=401,
                    out=str(Path(temporary) / "plan.json"),
                )
                module.build_plan(args)

    def test_recorded_upload_is_never_retried_without_new_deployment_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            plan_path = folder / "plan.json"
            state_path = folder / "state.json"
            plan = {
                "planHash": "approved",
                "target": {"tenantId": "tenant", "subscriptionId": "subscription"},
                "resourceGroup": "rg",
                "appName": "app",
                "artifact": {"path": str(folder / "app.zip"), "sha256": "artifact"},
                "verification": {},
            }
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            state_path.write_text(
                json.dumps(
                    {
                        "planHash": "approved",
                        "phase": "upload-started",
                        "knownDeploymentIds": ["old"],
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch.object(module, "load_plan", return_value=plan),
                patch.object(module, "file_hash", return_value="artifact"),
                patch.object(module, "ensure_target"),
                patch.object(module, "webapp_exists"),
                patch.object(
                    module,
                    "deployments",
                    return_value=[{"id": "old", "complete": True, "status": 4}],
                ),
                patch.object(module, "run_command") as run,
            ):
                with self.assertRaises(module.AmbiguousDeploymentError):
                    module.apply_plan(
                        plan_path,
                        "approved",
                        state_path,
                        resume_only=False,
                        timeout=1,
                        interval=0,
                    )
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
