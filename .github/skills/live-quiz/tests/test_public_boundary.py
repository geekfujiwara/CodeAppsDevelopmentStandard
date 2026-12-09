import importlib.util
import tempfile
import unittest
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts/validate_public_boundary.py"
SPEC = importlib.util.spec_from_file_location("validate_public_boundary", SCRIPT)
subject = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(subject)


class PublicBoundaryTests(unittest.TestCase):
    def test_public_skill_and_template_are_clean(self):
        self.assertEqual(subject.scan_tree(SKILL, generated=False), [])

    def test_private_values_are_rejected_but_ignored_env_is_not_scanned(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            private_guid = "aaaaaaaa-bbbb-" + "cccc-dddd-" + "eeeeeeeeeeee"
            private_email = "operator@" + "company.example"
            private_host = "https://real-" + "resource.azurefd.net"
            private_source = "S" + "TU-Quiz"
            (root / "example.ts").write_text(
                "const tenant = '" + private_guid + "';\n"
                "const account = '" + private_email + "';\n"
                "const origin = '" + private_host + "';\n"
                "const access_token = '" + "very-secret-value" + "';\n"
                "const source = '" + private_source + "';\n",
                encoding="utf-8",
            )
            (root / ".env").write_text(
                "AZURE_TENANT_ID=" + private_guid + "\n",
                encoding="utf-8",
            )
            findings = subject.scan_tree(root, generated=False)
            self.assertTrue(any("GUID" in finding for finding in findings))
            self.assertTrue(any("email" in finding for finding in findings))
            self.assertTrue(any("Azure host" in finding for finding in findings))
            self.assertTrue(any("secret-like" in finding for finding in findings))
            self.assertFalse(any(".env:" in finding for finding in findings))

    def test_generated_mode_rejects_unresolved_tokens(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "generated.ts").write_text("const value = '${REQUIRED_VALUE}';\n", encoding="utf-8")
            self.assertTrue(any("unresolved scaffold token" in item
                                for item in subject.scan_tree(root, generated=True)))


if __name__ == "__main__":
    unittest.main()
