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
                [sys.executable, str(VALIDATOR), "--mode", mode, *flags, str(draft)],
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
