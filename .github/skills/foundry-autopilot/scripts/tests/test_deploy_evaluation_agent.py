from __future__ import annotations

import importlib.util
import os
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parents[1]


def load(name: str):
    path = SCRIPT_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"test_{name}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


ENV = {
    "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/demo",
    "AGENT_NAME": "mol",
    "ACR_LOGIN_SERVER": "example.azurecr.io",
    "AGENT_IMAGE_NAME": "mol-agent",
    "PUBLISHER_PREFIX": "aiv",
    "DATAVERSE_URL": "https://example.crm7.dynamics.com",
    "EVAL_ANALYSIS_MODEL_DEPLOYMENT": "lightweight-judge",
}


class EvaluationAgentDeployTests(unittest.TestCase):
    def test_deployment_preserves_sessions_unless_recycling_is_explicit(self) -> None:
        module = load("deploy_evaluation_agent")
        for recycle in (False, True):
            with self.subTest(recycle=recycle), ExitStack() as stack:
                for name in ("ensure_evaluation_model", "run_child", "grant_foundry_role", "write_env_value"):
                    stack.enter_context(patch.object(module, name))
                stack.enter_context(patch.object(module, "latest_version", return_value=None))
                stack.enter_context(patch.object(module, "foundry_request", return_value={
                    "version": "2", "status": "active",
                    "instance_identity": {"principal_id": "principal", "client_id": "client"},
                }))
                recycling = stack.enter_context(patch.object(module, "recycle_evaluation_sessions"))
                kwargs = {"recycle_sessions": True} if recycle else {}
                module.deploy(Path("test.env"), ENV, "teammate-evaluation", "tag",
                              provision_schedule=False, **kwargs)
                self.assertEqual(recycling.call_count, int(recycle))

    def test_body_has_invocations_only_and_no_m365_publish_contract(self) -> None:
        module = load("deploy_evaluation_agent")
        body = module.body_for(ENV, "mol-evaluation", "20261208170000")
        self.assertEqual(
            body["definition"]["container_protocol_versions"],
            [{"protocol": "invocations", "version": "v1"}],
        )
        self.assertEqual(
            body["agent_endpoint"]["protocols"],
            ["invocations"],
        )
        self.assertEqual(
            body["definition"]["environment_variables"]["EVALUATION_AGENT_MODE"],
            "true",
        )
        self.assertEqual(
            body["definition"]["environment_variables"]["EVAL_ANALYSIS_MODEL_DEPLOYMENT"],
            "lightweight-judge",
        )
        self.assertNotIn("digital_worker_type", body)
        self.assertNotIn("publishAsAutopilot", body)
        self.assertNotIn("teamsAppId", body)

    def test_lightweight_deployment_is_required(self) -> None:
        module = load("deploy_evaluation_agent")
        with self.assertRaises(module.DeployError):
            module.body_for(
                {key: value for key, value in ENV.items() if key != "EVAL_ANALYSIS_MODEL_DEPLOYMENT"},
                "mol-evaluation",
                "tag",
            )

    def test_schedule_can_target_the_evaluation_agent_without_changing_mol(self) -> None:
        module = load("provision_schedule_trigger")
        with patch.dict(os.environ, ENV, clear=False):
            body = module.workflow_body("japaneast", 15, "mol-evaluation")
        uri = body["properties"]["definition"]["actions"]["Run_due_schedules"]["inputs"]["uri"]
        self.assertIn("/agents/mol-evaluation/endpoint/protocols/invocations", uri)
        self.assertNotIn("AGENT_NAME", uri)


if __name__ == "__main__":
    unittest.main()
