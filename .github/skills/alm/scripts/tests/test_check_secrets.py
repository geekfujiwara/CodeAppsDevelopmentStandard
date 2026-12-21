from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_ROOT))
import check_secrets


class CheckSecretsTests(unittest.TestCase):
    def test_only_added_lines_are_checked(self):
        diff = (
            " context value\n"
            "--- a/file.py\n"
            "+++ b/file.py\n"
            "@@ -1 +1 @@\n"
            "-old value\n"
            "+new value\n"
        )
        self.assertEqual(check_secrets.added_lines(diff), ["new value"])

    def test_short_values_match_as_tokens_not_substrings(self):
        self.assertFalse(check_secrets.value_in_line("qz9", "qz9MODULE = load()"))
        self.assertTrue(check_secrets.value_in_line("qz9", 'query = "qz9"'))
        self.assertFalse(check_secrets.value_in_line("30", "response.status = 302"))
        self.assertTrue(check_secrets.value_in_line("30", "version = 30"))

    def test_long_secret_values_match_even_when_embedded(self):
        self.assertTrue(
            check_secrets.value_in_line(
                "long-secret-value", "prefix-long-secret-value-suffix"
            )
        )


if __name__ == "__main__":
    unittest.main()
