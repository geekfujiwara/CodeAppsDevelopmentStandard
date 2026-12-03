"""Delegated consent stays bound to the hired agent user when requested."""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "grant_agent_graph_scopes.py"
SPEC = importlib.util.spec_from_file_location("grant_agent_graph_scopes", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


class PrincipalGrantTests(unittest.TestCase):
    def test_principal_grant_does_not_reuse_a_tenant_wide_grant(self):
        grants = [
            {"resourceId": "resource", "consentType": "AllPrincipals", "scope": "WorkIQAgent.Ask"},
            {"id": "principal", "resourceId": "resource", "consentType": "Principal",
             "principalId": "agent-user", "scope": "WorkIQAgent.Ask"},
        ]
        with patch.object(MODULE, "graph_collection", return_value=grants):
            self.assertIsNone(MODULE.resource_grant(object(), "client", "other", "agent-user"))
            self.assertEqual(
                MODULE.resource_grant(object(), "client", "resource", "agent-user")["id"],
                "principal",
            )
            self.assertEqual(MODULE.resource_grant(object(), "client", "resource")["consentType"],
                             "AllPrincipals")

    def test_duplicate_principal_grants_are_rejected(self):
        grants = [
            {"resourceId": "resource", "consentType": "Principal", "principalId": "agent-user"},
            {"resourceId": "resource", "consentType": "Principal", "principalId": "agent-user"},
        ]
        with patch.object(MODULE, "graph_collection", return_value=grants):
            with self.assertRaisesRegex(RuntimeError, "Multiple matching"):
                MODULE.resource_grant(object(), "client", "resource", "agent-user")


if __name__ == "__main__":
    unittest.main()
