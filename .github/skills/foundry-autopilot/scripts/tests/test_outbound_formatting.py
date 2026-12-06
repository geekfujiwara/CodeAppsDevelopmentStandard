"""Teams Markdown keeps bold markers renderable in Japanese sentences."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "templates"
    / "foundry-autopilot"
    / "__PKG__"
    / "outbound_formatting.py"
)
SPEC = importlib.util.spec_from_file_location("outbound_formatting", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class OutboundFormattingTests(unittest.TestCase):
    def test_bold_gets_outer_spaces_next_to_japanese_and_latin_text(self):
        self.assertEqual(
            MODULE.normalize_teams_markdown("確認**重要**項目です"),
            "確認 **重要** 項目です",
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown("Release**ready**today"),
            "Release **ready** today",
        )

    def test_existing_spacing_and_punctuation_are_preserved(self):
        source = "**重要**：確認です。これは **完了** です。"
        self.assertEqual(MODULE.normalize_teams_markdown(source), source)

    def test_code_blocks_and_inline_code_are_not_reformatted(self):
        source = (
            "``値**そのまま**保持``\n"
            "````\n"
            "raw**code**value\n"
            "```\n"
            "still**code**value\n"
            "````\n"
        )
        self.assertEqual(MODULE.normalize_teams_markdown(source), source)
        surrounding = "コード `x` と確認**重要**です"
        self.assertEqual(
            MODULE.normalize_teams_markdown(surrounding),
            "コード `x` と確認 **重要** です",
        )
        unmatched = "`code` and ` literal 確認**重要**です"
        self.assertEqual(
            MODULE.normalize_teams_markdown(unmatched),
            "`code` and ` literal 確認 **重要** です",
        )
        unmatched_then_next_line = (
            "` literal 確認**重要**です\n"
            "次も**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(unmatched_then_next_line),
            (
                "` literal 確認 **重要** です\n"
                "次も **重要** です\n"
            ),
        )
        multiline_code = (
            "before ``code\n"
            "raw**code**value`` and 確認**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(multiline_code),
            (
                "before ``code\n"
                "raw**code**value`` and 確認 **重要** です\n"
            ),
        )
        raw_html = '<a href="/a**b**c">確認**重要**です</a>'
        self.assertEqual(
            MODULE.normalize_teams_markdown(raw_html),
            '<a href="/a**b**c">確認 **重要** です</a>',
        )
        quoted_html = '<span title="a>b**c**d">確認**重要**です</span>'
        self.assertEqual(
            MODULE.normalize_teams_markdown(quoted_html),
            '<span title="a>b**c**d">確認 **重要** です</span>',
        )
        multiline_html = (
            '<span title="first\n'
            'second**raw**line">確認**重要**です</span>'
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(multiline_html),
            (
                '<span title="first\n'
                'second**raw**line">確認 **重要** です</span>'
            ),
        )
        strong_and_code = "確認**重要**です `raw**code**value`"
        self.assertEqual(
            MODULE.normalize_teams_markdown(strong_and_code),
            "確認 **重要** です `raw**code**value`",
        )
        strong_with_code = "確認**重要`code`値**です"
        self.assertEqual(
            MODULE.normalize_teams_markdown(strong_with_code),
            "確認 **重要`code`値** です",
        )
        escaped = r"foo\**bar**baz"
        self.assertEqual(MODULE.normalize_teams_markdown(escaped), escaped)

    def test_link_destinations_and_bare_urls_are_not_reformatted(self):
        source = (
            "確認[bold](https://example.test/a**b**c)の後 "
            "https://example.test/x**y**z\n"
        )
        self.assertEqual(MODULE.normalize_teams_markdown(source), source)
        multiline_link = "[x](\n /a**b**c\n)\n"
        self.assertEqual(
            MODULE.normalize_teams_markdown(multiline_link),
            multiline_link,
        )

    def test_reference_link_target_is_not_reformatted(self):
        source = "[source]: https://example.test/a**b**c\n"
        self.assertEqual(MODULE.normalize_teams_markdown(source), source)

    def test_multiline_reference_link_target_is_not_reformatted(self):
        source = "[ref]:\n  /docs/a**b**c\n  \"optional title\"\n"
        self.assertEqual(MODULE.normalize_teams_markdown(source), source)
        column_zero = "[ref]:\n/docs/a**b**c\n\n[ref]\n"
        self.assertEqual(
            MODULE.normalize_teams_markdown(column_zero),
            column_zero,
        )
        multiline_title = (
            '[ref]: /url "first\n'
            'second**bold**line"\n\n'
            "[ref]\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(multiline_title),
            multiline_title,
        )
        container = "> [ref]: /docs/a**b**c\n"
        self.assertEqual(
            MODULE.normalize_teams_markdown(container),
            container,
        )
        escaped_title = (
            "[ref]:\n"
            "  /docs/a**b**c\n"
            '  "title with \\"quote\\" pre**bold**post"\n'
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(escaped_title),
            escaped_title,
        )
        ordinary_after = (
            "[ref]: /url\n"
            "  普通**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(ordinary_after),
            "[ref]: /url\n  普通 **重要** です\n",
        )
        completed_title_then_prose = (
            '[ref]: /url "title"\n'
            '"普通**重要**です"\n'
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(completed_title_then_prose),
            (
                '[ref]: /url "title"\n'
                '"普通 **重要** です"\n'
            ),
        )
        column_zero_title = (
            "[ref]: /url\n"
            '"普通**重要**"\n'
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(column_zero_title),
            column_zero_title,
        )
        ordered_list_fence = (
            "1. item\n"
            "   ~~~\n"
            "   code**raw**text\n"
            "   ~~~\n"
            "普通**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(ordered_list_fence),
            (
                "1. item\n"
                "   ~~~\n"
                "   code**raw**text\n"
                "   ~~~\n"
                "普通 **重要** です\n"
            ),
        )
        blank_in_list_fence = (
            "- item\n"
            "  ```\n"
            "  one**raw**\n"
            "\n"
            "  two**raw**\n"
            "  ```\n"
            "普通**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(blank_in_list_fence),
            (
                "- item\n"
                "  ```\n"
                "  one**raw**\n"
                "\n"
                "  two**raw**\n"
                "  ```\n"
                "普通 **重要** です\n"
            ),
        )
        changing_list_marker = (
            "- ```\n"
            "  code\n"
            "1. outside**bold**text\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(changing_list_marker),
            (
                "- ```\n"
                "  code\n"
                "1. outside **bold** text\n"
            ),
        )
        blank_before_prose = "[ref]:\n\n普通**重要**です\n"
        self.assertEqual(
            MODULE.normalize_teams_markdown(blank_before_prose),
            "[ref]:\n\n普通 **重要** です\n",
        )
        fence_after_reference = (
            "[ref]:\n"
            "```\n"
            "code**raw**\n"
            "```\n"
            "after**bold**\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(fence_after_reference),
            (
                "[ref]:\n"
                "```\n"
                "code**raw**\n"
                "```\n"
                "after **bold**\n"
            ),
        )
        continued_target_title = (
            "[ref]:\n"
            '  /url "title"\n'
            '  "普通**重要**です"\n'
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(continued_target_title),
            (
                "[ref]:\n"
                '  /url "title"\n'
                '  "普通 **重要** です"\n'
            ),
        )

    def test_multiline_code_and_container_fences_are_preserved(self):
        source = (
            "``raw**code**\n"
            "across lines``\n"
            "> ```\n"
            "> raw**code**value\n"
            "> ```\n"
        )
        self.assertEqual(MODULE.normalize_teams_markdown(source), source)

    def test_indented_code_and_list_marker_inside_fence_are_preserved(self):
        source = (
            "    raw**code**value\n"
            "\n"
            "普通**重要**です\n"
            "```\n"
            "- ```\n"
            "raw**code**value\n"
            "```\n"
        )
        expected = (
            "    raw**code**value\n"
            "\n"
            "普通 **重要** です\n"
            "```\n"
            "- ```\n"
            "raw**code**value\n"
            "```\n"
        )
        self.assertEqual(MODULE.normalize_teams_markdown(source), expected)
        list_fence = (
            "1.  ```\n"
            "    raw**code**value\n"
            "    ```\n"
            "普通**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(list_fence),
            (
                "1.  ```\n"
                "    raw**code**value\n"
                "    ```\n"
                "普通 **重要** です\n"
            ),
        )
        sibling_list = (
            "- ```\n"
            "  code**raw**\n"
            "- outside**bold**text\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(sibling_list),
            (
                "- ```\n"
                "  code**raw**\n"
                "- outside **bold** text\n"
            ),
        )
        exiting_blockquote_fence = (
            "> ```\n"
            "> code\n"
            "outside**bold**text\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(exiting_blockquote_fence),
            (
                "> ```\n"
                "> code\n"
                "outside **bold** text\n"
            ),
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(
                "- item\n    普通**重要**です\n"
            ),
            "- item\n    普通 **重要** です\n",
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(
                "- \n\n    code**raw**value\n"
            ),
            "- \n\n    code**raw**value\n",
        )
        top_level_false_close = (
            "```\n"
            "inside\n"
            "    ```\n"
            "still**code**value\n"
            "```\n"
            "普通**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(top_level_false_close),
            (
                "```\n"
                "inside\n"
                "    ```\n"
                "still**code**value\n"
                "```\n"
                "普通 **重要** です\n"
            ),
        )
        invalid_info_fence = (
            "```bad`info\n"
            "普通**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(invalid_info_fence),
            "```bad`info\n普通 **重要** です\n",
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown("  \traw**code**value\n"),
            "  \traw**code**value\n",
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown("-     raw**code**value\n"),
            "-     raw**code**value\n",
        )
        indented_list_fence = (
            "    - ```\n"
            "    raw\n"
            "普通**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(indented_list_fence),
            (
                "    - ```\n"
                "    raw\n"
                "普通 **重要** です\n"
            ),
        )
        blockquote_fence = (
            ">   ```\n"
            "> raw**code**value\n"
            ">   ```\n"
            "普通**重要**です\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(blockquote_fence),
            (
                ">   ```\n"
                "> raw**code**value\n"
                ">   ```\n"
                "普通 **重要** です\n"
            ),
        )

    def test_case_insensitive_urls_and_angle_link_destinations_are_preserved(self):
        source = (
            "HTTPS://example.test/a**b**c\n"
            "[label](<https://example.test/a)b**c**d>)\n"
            "\n"
            "[ref]: /docs/a**b**c\n"
        )
        self.assertEqual(MODULE.normalize_teams_markdown(source), source)
        escaped_label = "[a\\]]: /docs/a**b**c\n"
        self.assertEqual(
            MODULE.normalize_teams_markdown(escaped_label),
            escaped_label,
        )
        shortcut = (
            "[foo**bar**baz]\n\n"
            "[foo**bar**baz]: https://example.test\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(shortcut),
            shortcut,
        )
        full_reference = (
            "[before**display**after][foo**bar**baz]\n\n"
            "[foo**bar**baz]: https://example.test\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(full_reference),
            (
                "[before **display** after][foo**bar**baz]\n\n"
                "[foo**bar**baz]: https://example.test\n"
            ),
        )
        display_also_a_label = (
            "alpha[foo**bar**baz][target]omega\n\n"
            "[foo**bar**baz]: https://example.test/foo\n"
            "[target]: https://example.test/target\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(display_also_a_label),
            (
                "alpha[foo **bar** baz][target]omega\n\n"
                "[foo**bar**baz]: https://example.test/foo\n"
                "[target]: https://example.test/target\n"
            ),
        )
        code_only_definition = (
            "    [foo**bar**baz]: https://example.test\n"
            "alpha[foo**bar**baz]omega\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(code_only_definition),
            (
                "    [foo**bar**baz]: https://example.test\n"
                "alpha[foo **bar** baz]omega\n"
            ),
        )
        fenced_only_definition = (
            "```\n"
            "[foo**bar**baz]: https://example.test\n"
            "```\n"
            "alpha[foo**bar**baz]omega\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(fenced_only_definition),
            (
                "```\n"
                "[foo**bar**baz]: https://example.test\n"
                "```\n"
                "alpha[foo **bar** baz]omega\n"
            ),
        )
        multiline_references = (
            "[foo\nbar**baz**qux]\n\n"
            "[display][foo\nbar**baz**qux]\n\n"
            "[foo\nbar**baz**qux][]\n\n"
            "[foo\nbar**baz**qux]: https://example.test\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(multiline_references),
            multiline_references,
        )
        duplicate_definition = (
            "[ref]: /first\n"
            "[ref]: /docs/a**b**c\n"
            "\n"
            "[ref]\n"
        )
        self.assertEqual(
            MODULE.normalize_teams_markdown(duplicate_definition),
            duplicate_definition,
        )


if __name__ == "__main__":
    unittest.main()
