import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
GITHUB = ROOT / ".github"
SKILLS = GITHUB / "skills"


class AzureAppsOwnershipContractTests(unittest.TestCase):
    def test_agent_routes_templates_through_one_azure_apps_skill(self):
        agent = (GITHUB / "agents/GeekPowerCode.agent.md").read_text(encoding="utf-8")
        self.assertIn(".github/skills/azure-apps/SKILL.md", agent)
        self.assertIn("azure-apps/templates/live-quiz/", agent)
        self.assertNotIn(".github/skills/live-quiz/SKILL.md", agent)
        self.assertIn(".github/skills/README.md", agent)
        self.assertLessEqual(len(agent.splitlines()), 100)

    def test_live_quiz_is_a_template_not_a_skill(self):
        self.assertTrue((SKILLS / "azure-apps/templates/live-quiz/scaffold.json").is_file())
        self.assertFalse((SKILLS / "live-quiz").exists())
        catalog = (SKILLS / "README.md").read_text(encoding="utf-8")
        self.assertIn("[azure-apps](azure-apps/SKILL.md)", catalog)
        self.assertNotIn("[live-quiz](live-quiz/SKILL.md)", catalog)

    def test_prompt_and_infrastructure_point_at_the_owner_skill(self):
        prompt = (GITHUB / "prompts/live-quiz.prompt.md").read_text(encoding="utf-8")
        self.assertIn(".github/skills/azure-apps/SKILL.md", prompt)
        self.assertIn("templates/live-quiz/", prompt)
        infrastructure = (SKILLS / "azure-infra/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("../azure-apps/SKILL.md", infrastructure)
        self.assertIn("azure-apps/templates/", infrastructure)


if __name__ == "__main__":
    unittest.main()
