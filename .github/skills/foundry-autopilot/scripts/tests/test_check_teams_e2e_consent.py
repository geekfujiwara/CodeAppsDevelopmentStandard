"""Teams E2E delegated-consent contract without tenant mutations."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "check_teams_e2e_consent.py"
SPEC = importlib.util.spec_from_file_location(
    "check_teams_e2e_consent", SCRIPT
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class TeamsConsentTests(unittest.TestCase):
    def permissions(self, admin: set[str] | None = None) -> list[dict]:
        admin = admin or set()
        return [
            {
                "value": scope,
                "type": "Admin" if scope in admin else "User",
                "isEnabled": True,
            }
            for scope in MODULE.REQUIRED_SCOPES
        ]

    def grant(self, scopes: list[str] = None) -> list[dict]:
        return [{
            "consentType": "Principal",
            "principalId": "owner-id",
            "scope": " ".join(
                MODULE.REQUIRED_SCOPES if scopes is None else scopes
            ),
        }]

    def test_current_user_only_grant_is_ready_without_admin_consent(self):
        result = MODULE.assess_consent(
            permissions=self.permissions(),
            grants=self.grant(),
            owner_id="owner-id",
        )
        self.assertTrue(result["ready"])
        self.assertFalse(result["adminConsentRequiredByScope"])
        self.assertTrue(result["ownerBound"])
        self.assertFalse(result["tenantWideGrant"])

    def test_missing_user_scopes_only_need_the_owner_browser_consent(self):
        result = MODULE.assess_consent(
            permissions=self.permissions(),
            grants=self.grant(["User.Read", "Chat.Read"]),
            owner_id="owner-id",
        )
        self.assertFalse(result["ready"])
        self.assertTrue(result["userConsentCanSupplyMissing"])
        self.assertIn("Chat.Create", result["missingScopes"])
        self.assertFalse(result["adminConsentRequiredByScope"])

    def test_admin_scope_is_reported_as_a_real_admin_gate(self):
        result = MODULE.assess_consent(
            permissions=self.permissions({"Mail.ReadBasic"}),
            grants=self.grant(),
            owner_id="owner-id",
        )
        self.assertTrue(result["ready"])
        self.assertTrue(result["adminConsentRequiredByScope"])
        self.assertFalse(result["userConsentCanSupplyMissing"])

    def test_tenant_wide_grant_is_not_an_owner_only_e2e_client(self):
        grants = [{
            "consentType": "AllPrincipals",
            "scope": " ".join(MODULE.REQUIRED_SCOPES),
        }]
        result = MODULE.assess_consent(
            permissions=self.permissions(),
            grants=grants,
            owner_id="owner-id",
        )
        self.assertFalse(result["ready"])
        self.assertFalse(result["ownerBound"])
        self.assertTrue(result["tenantWideGrant"])
        self.assertEqual(
            sorted(result["missingScopes"]),
            sorted(MODULE.REQUIRED_SCOPES),
        )


if __name__ == "__main__":
    unittest.main()
