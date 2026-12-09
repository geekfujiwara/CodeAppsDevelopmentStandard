import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
SKILL = Path(__file__).resolve().parents[1]
TEMPLATE = SKILL / "templates/live-quiz-azure"
SCAFFOLD = ROOT / ".github/skills/update-skills/scripts/scaffold_from_template.py"


class LiveQuizScaffoldTests(unittest.TestCase):
    def test_template_generates_without_unresolved_values(self):
        values = {
            "APP_DISPLAY_NAME": "Example Live Quiz",
            "APP_SHORT_NAME": "Example Quiz",
            "APP_SHORT_NAME_UPPER": "EXAMPLE QUIZ",
            "APP_SLUG": "example-live-quiz",
            "APP_NPM_NAME": "example-live-quiz",
            "APP_NPM_SCOPE": "@example-live-quiz",
            "EVENT_LABEL": "LIVE QUIZ",
            "QUESTION_COUNT": "10",
            "QUIZ_THEME": "Cloud fundamentals",
            "AZURE_ACCOUNT": "owner@example.com",
            "AZURE_TENANT_ID": "00000000-0000-0000-0000-000000000000",
            "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000000",
            "AZURE_RESOURCE_GROUP": "rg-example-live-quiz",
            "AZURE_LOCATION": "japaneast",
            "RESOURCE_PREFIX": "example-live-quiz",
            "PRIMARY_ADMIN_UPN": "owner@example.com",
            "ACCESS_TENANT_DOMAIN_MAP": "00000000-0000-0000-0000-000000000000=example.com",
            "DIAGNOSTIC_WORKSPACE_RESOURCE_ID": "",
            "ALWAYS_READY_INSTANCES": "0",
            "EXPECTED_PARTICIPANTS": "300",
        }
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "app"
            command = [
                sys.executable, str(SCAFFOLD),
                "--template", str(TEMPLATE),
                "--target", str(target),
                "--write-env", str(target / ".env"),
            ]
            for key, value in values.items():
                if value:
                    command.extend(["--var", f"{key}={value}"])
            completed = subprocess.run(command, cwd=ROOT, check=False,
                                       capture_output=True, text=True,
                                       encoding="utf-8", errors="replace")
            self.assertEqual(completed.returncode, 0, (completed.stderr or "") + (completed.stdout or ""))
            package = json.loads((target / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(package["name"], "example-live-quiz")
            self.assertIn(".env", (target / ".gitignore").read_text(encoding="utf-8"))
            self.assertTrue((target / ".env").is_file())
            text_files = [path for path in target.rglob("*")
                          if path.is_file() and path.name != ".env" and ".git" not in path.parts]
            unresolved = []
            for path in text_files:
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                if re.search(r"\$\{[A-Z][A-Z0-9_]*\}", text):
                    unresolved.append(path.relative_to(target).as_posix())
            self.assertEqual(unresolved, [])
            self.assertFalse((target / "package-lock.json").exists())


if __name__ == "__main__":
    unittest.main()
