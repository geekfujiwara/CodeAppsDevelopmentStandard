"""Profile image generation uses shared Foundry authentication."""

from __future__ import annotations

import base64
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "generate_profile_image.py"
spec = importlib.util.spec_from_file_location("generate_profile_image", SCRIPT_PATH)
generator = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(generator)


class GenerateProfileImageTests(unittest.TestCase):
    def test_uses_shared_auth_session_and_writes_the_generated_png(self) -> None:
        image_bytes = b"png-image"
        response = Mock(status_code=200)
        response.json.return_value = {"data": [{"b64_json": base64.b64encode(image_bytes).decode()}]}
        session = Mock()
        session.post.return_value = response

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prompt = root / "prompt.txt"
            prompt.write_text("A genderless fairy creature", encoding="utf-8")
            output = root / "assets" / "profile.png"
            with (
                patch.object(generator.auth_helper, "get_session", return_value=session) as get_session,
                patch.object(sys, "argv", [
                    str(SCRIPT_PATH), "--prompt-file", str(prompt), "--out", str(output)
                ]),
                patch.dict(os.environ, {
                    "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/example",
                    "IMAGE_MODEL_DEPLOYMENT": "gpt-image-existing",
                }, clear=True),
            ):
                self.assertEqual(generator.main(), 0)
            self.assertEqual(output.read_bytes(), image_bytes)

        get_session.assert_called_once_with("https://ai.azure.com/.default")
        self.assertEqual(
            session.post.call_args.args[0],
            "https://example.services.ai.azure.com/openai/v1/images/generations",
        )
        self.assertEqual(
            session.post.call_args.kwargs["json"]["model"],
            "gpt-image-existing",
        )


if __name__ == "__main__":
    unittest.main()
