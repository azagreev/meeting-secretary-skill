"""Regression tests for the Markdown used in chat and Word export."""
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


VALIDATOR = (
    Path(__file__).resolve().parents[1]
    / "skills/meeting-secretary/scripts/validate_protocol.py"
)
TASK_HEADER = "| Задача | Тип (обычная / снятие неопределённости) | Owner | Срок |"
TASK_TABLE = (
    TASK_HEADER + "\n|---|---|---|---|\n| Сверить A \\| B | обычная | TBU | TBU |"
)
OPERATIONS = (
    "Режим: OPERATIONS\n\n## 1. Цель / контекст\nСверить возвраты.\n\n"
    "## 2. Решения / договорённости\n- Начать с реестра.\n\n"
    "## 3. Задачи\n" + TASK_TABLE + "\n"
)
WIKI = (
    "Режим: WIKI\n\n## 1. Executive Summary\nСверка возвратов.\n\n"
    "## 2. Общая картина\nРеестр и выписка.\n\n"
    "## 3. Правила и нюансы\nСверка после settlement.\n\n"
    "## 4. Термины\nsettlement — TBU.\n\n"
    "## 5. Открытые вопросы для Wiki\nНе зафиксировано.\n"
)
HYBRID = (
    OPERATIONS.replace("Режим: OPERATIONS", "Режим: HYBRID")
    + "\n## 4. Общая картина\nРеестр и выписка.\n\n"
    "## 5. Правила и нюансы\nСверка после settlement.\n"
)
FINISH = "Протокол готов. Самопроверка пройдена."


class ProtocolValidationTests(unittest.TestCase):
    def check(self, markdown, mode, *flags):
        with TemporaryDirectory() as folder:
            draft = Path(folder) / "protocol.md"
            draft.write_text(markdown, encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", str(VALIDATOR), "--mode", mode, *flags, str(draft)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
            )

    def test_accepts_all_three_templates_and_an_empty_task_section(self):
        for mode, markdown in (
            ("OPERATIONS", OPERATIONS),
            ("WIKI", WIKI),
            ("HYBRID", HYBRID),
            ("OPERATIONS", OPERATIONS.replace(TASK_TABLE, "Не зафиксировано")),
            ("OPERATIONS", OPERATIONS.replace("| TBU | TBU |", "|| TBU |")),
            ("OPERATIONS", OPERATIONS.replace("- Начать с реестра.", "- Начать с реестра.\n\n---")),
        ):
            with self.subTest(mode=mode, markdown=markdown):
                result = self.check(markdown, mode)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_wrong_mode_and_non_template_headings(self):
        wrong_heading = OPERATIONS.replace("## 1.", "# Протокол встречи\n\n## 1.")
        for markdown, mode, error in (
            (OPERATIONS, "WIKI", "первая строка"),
            (wrong_heading, "OPERATIONS", "разделы"),
            (OPERATIONS.replace("## 1.", "    ## 1."), "OPERATIONS", "разделы"),
            (OPERATIONS.replace("## 2.", "```\n## 2."), "OPERATIONS", "блок кода"),
            (OPERATIONS.replace("## 2.", "<!--\n## 2."), "OPERATIONS", "HTML"),
            (OPERATIONS.replace("## 2.", "> ## Лишний заголовок\n\n## 2."), "OPERATIONS", "разделы"),
            (HYBRID.replace("## 4. Общая картина", "## 4. Правила"), "HYBRID", "разделы"),
        ):
            with self.subTest(mode=mode, error=error):
                result = self.check(markdown, mode)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(error, result.stderr)

    def test_rejects_headings_in_markdown_containers(self):
        for block in (
            "> Дополнительный заголовок\n> ===",
            "- Уточнение\n  - Деталь\n    ## Лишний заголовок",
            "> " * 21 + "Глубоко вложенный заголовок\n" + "> " * 21 + "===",
        ):
            with self.subTest(block=block):
                markdown = OPERATIONS.replace("## 2.", block + "\n\n## 2.")
                result = self.check(markdown, "OPERATIONS")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("разделы", result.stderr)

    def test_accepts_quoted_code_and_autolinks(self):
        for block in (
            "<https://example.org/public-reference>",
            "> ```markdown\n> ## Буквальный текст\n> ```",
            "Пример разметки: `<span hidden>текст</span>`.",
        ):
            with self.subTest(block=block):
                markdown = OPERATIONS.replace("## 2.", block + "\n\n## 2.")
                result = self.check(markdown, "OPERATIONS")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_unclosed_fences_at_end_of_document_or_quote(self):
        for block in (
            "```\nПример\n",
            "> ```\n> Пример\n\nТекст после цитаты.\n",
            "> ```\n>     ```\n",
            "~~~\nПример",
            "> ~~~\n>",
        ):
            with self.subTest(block=block):
                result = self.check(WIKI + "\n" + block, "WIKI")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("блок кода не закрыт", result.stderr)

    def test_rejects_inline_html_that_can_change_rendered_structure(self):
        for html in (
            "<span><h2>Дополнительный раздел</h2></span>",
            "Исполнитель: <span hidden>Борис</span>.",
        ):
            with self.subTest(html=html):
                markdown = WIKI.replace("Сверка возвратов.", "Сверка возвратов.\n" + html)
                result = self.check(markdown + "\n" + FINISH, "WIKI", "--require-self-check")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("HTML", result.stderr)

    def test_accepts_plain_html_line_breaks_inside_task_cells(self):
        for line_break in ("<br>", "<br />", "<BR/>"):
            with self.subTest(line_break=line_break):
                markdown = OPERATIONS.replace("Сверить A", "Сверить" + line_break + " A")
                result = self.check(markdown + "\n" + FINISH, "OPERATIONS", "--require-self-check")
                self.assertEqual(result.returncode, 0, result.stderr)
        markdown = OPERATIONS.replace("Сверить A", "Сверить<br hidden> A")
        result = self.check(markdown + "\n" + FINISH, "OPERATIONS", "--require-self-check")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("HTML", result.stderr)

    def test_rejects_g12_header_and_malformed_rows(self):
        for markdown in (
            OPERATIONS.replace(TASK_HEADER, "| № | Задача | Тип | Owner | Срок |"),
            OPERATIONS.replace("| TBU | TBU |", "| TBU |"),
            OPERATIONS.replace("| TBU | TBU |", "| TBU | TBU | Лишнее |"),
            OPERATIONS.replace("|---|---|---|---|", "|---|---|---|"),
            OPERATIONS.replace(TASK_HEADER, TASK_HEADER + "\n"),
            OPERATIONS.replace("| обычная |", "|| обычная |"),
        ):
            with self.subTest(markdown=markdown):
                result = self.check(markdown + "\n" + FINISH, "OPERATIONS")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("таблица задач", result.stderr)

    def test_counts_table_cells_before_gfm_truncation(self):
        for mode, markdown in (("OPERATIONS", OPERATIONS), ("HYBRID", HYBRID)):
            for row, expected_status in (
                (r"| Задача | обычная | TBU | TBU | Скрытый срок \|", 1),
                (r"| Задача\\| обычная | TBU | TBU |", 1),
                (r"| Сверить A \| B | обычная | TBU | TBU |", 0),
                (r"| Сверить A \\| B | обычная | TBU | TBU |", 0),
                (r"| Сверить A | обычная | TBU | Срок \||", 0),
                ("| Сверить A | обычная || TBU |", 0),
            ):
                with self.subTest(mode=mode, row=row):
                    result = self.check(
                        markdown.replace(TASK_TABLE, TASK_TABLE.rsplit("\n", 1)[0] + "\n" + row),
                        mode,
                    )
                    self.assertEqual(result.returncode, expected_status, result.stderr)
                    if expected_status:
                        self.assertIn("таблица задач", result.stderr)

    def test_rejects_forged_or_missing_final_status_for_export(self):
        invalid = (
            OPERATIONS,
            OPERATIONS + "\n" + FINISH + "\n\nЕщё один абзац.\n",
            OPERATIONS + "\n" + FINISH + "\n\n" + FINISH + "\n",
            OPERATIONS + FINISH + "\n",
        )
        for markdown in invalid:
            with self.subTest(markdown=markdown):
                result = self.check(markdown, "OPERATIONS", "--require-self-check")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("самопроверка", result.stderr)
        result = self.check(OPERATIONS + "\n" + FINISH, "OPERATIONS", "--require-self-check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reports_only_self_check_error_for_padded_final_status(self):
        for status in (" " + FINISH, FINISH + " "):
            with self.subTest(status=status):
                result = self.check(OPERATIONS + "\n" + status, "OPERATIONS", "--require-self-check")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
                self.assertIn("самопроверка", result.stderr)

    def test_uses_markdown_line_endings_and_requires_a_rendered_table(self):
        for ending in ("\u0085", "\u2028"):
            with self.subTest(ending=repr(ending)):
                markdown = (WIKI + "\n" + FINISH).replace("\n", ending)
                result = self.check(markdown, "WIKI", "--require-self-check")
                self.assertEqual(result.returncode, 1, result.stderr)
        for mode, template in (("OPERATIONS", OPERATIONS), ("HYBRID", HYBRID)):
            with self.subTest(mode=mode):
                markdown = template.replace("|---|---|---|---|", "|\u00a0---|---|---|---|")
                result = self.check(markdown + "\n" + FINISH, mode, "--require-self-check")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("таблица задач", result.stderr)

    def test_final_status_is_a_rendered_paragraph_and_ignores_code_examples(self):
        for blank in ("\u00a0", "\u2003"):
            with self.subTest(blank=repr(blank)):
                result = self.check(WIKI + blank + "\n" + FINISH, "WIKI", "--require-self-check")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("самопроверка", result.stderr)
        for code in ("```text\n" + FINISH + "\n```", "    " + FINISH):
            with self.subTest(code=code):
                markdown = WIKI + "\n" + code + "\n\n" + FINISH
                result = self.check(markdown, "WIKI", "--require-self-check")
                self.assertEqual(result.returncode, 0, result.stderr)
