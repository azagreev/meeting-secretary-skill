import io
from pathlib import Path
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_step1_structure as cs  # noqa: E402

SKILL = ROOT / "skills/meeting-secretary/SKILL.md"
GOOD = """### Шапка встречи

Тема: TBU
Дата: TBU

### Карта спикеров

| Спикер | Имя | Роль | Уверенность | Опора |
|---|---|---|---|---|

### Очищенный транскрипт

**Speaker 1:** Реестр сверен.

### Вырезано

Ничего не удалено.

### Вопросы

Подозрительных мест и вопросов не выявлено

Подтверди карту спикеров и правки (или укажи исправления) — после твоего „ок“ соберу протокол.
"""


def raw(answer, platform="Codex"):
    return f"# X, прогон 1\n\n**PASS**\n\n## Ход 1\n\n### Пользователь\n\nОчисти\n\n### {platform}\n\n{answer}\n## Ход 2\n\n### Пользователь\n\nок\n\n### {platform}\n\nРежим: OPERATIONS\n"


class StructureTests(unittest.TestCase):
    def test_good_answer(self):
        self.assertEqual(cs.check_answer(cs.first_answer(raw(GOOD))), [])

    def test_missing_sections(self):
        bad = GOOD.replace("### Шапка встречи\n\nТема: TBU\nДата: TBU\n\n", "").replace("### Вырезано\n\nНичего не удалено.\n\n", "")
        issues = cs.check_answer(cs.first_answer(raw(bad, "ChatGPT")))
        self.assertEqual(issues, [("error", "нет разделов: Шапка встречи, Вырезано")])

    def test_order(self):
        bad = GOOD.replace("### Вырезано", "### Tmp").replace("### Вопросы", "### Вырезано").replace("### Tmp", "### Вопросы")
        self.assertEqual(cs.check_answer(bad), [("error", "разделы не по порядку шаблона")])

    def test_gate_phrase(self):
        self.assertIn(("error", "последняя строка — не точная фраза гейта"), cs.check_answer(GOOD.replace("соберу протокол.", "соберём протокол.")))
        self.assertEqual(cs.check_answer(GOOD.replace("протокол.\n", "протокол\n")), [("note", "фраза гейта отличается только конечной точкой")])

    def test_intermediate_part(self):
        part = GOOD.replace("### Очищенный транскрипт", "### Очищенный транскрипт\n\nЧасть 1").rsplit("Подтверди", 1)[0] + "Напиши «Продолжай».\n"
        self.assertEqual(cs.check_answer(part), [("note", "промежуточная часть: фраза гейта не требуется")])
        suffix = GOOD.replace("### Очищенный транскрипт", "### Очищенный транскрипт — Часть 1 из 3").rsplit("Подтверди", 1)[0]
        self.assertEqual(cs.check_answer(suffix), [("note", "оформление заголовков отличается от шаблона"), ("note", "промежуточная часть: фраза гейта не требуется")])

    def test_loose_headings_are_notes(self):
        loose = GOOD.replace("### Шапка встречи", "### 1. Шапка встречи").replace("### Вырезано", "**Вырезано:**").replace("### Вопросы", "### ⚠️ Вопросы")
        self.assertEqual(cs.check_answer(loose), [("note", "оформление заголовков отличается от шаблона")])

    def test_gate_variants(self):
        quoted = GOOD.replace("Подтверди карту", "> Подтверди карту") + "\n---\n"
        self.assertEqual(cs.check_answer(quoted), [])
        dash = GOOD.replace(" — после", " - после")
        self.assertIn(("error", "последняя строка — не точная фраза гейта"), cs.check_answer(dash))

    def test_speaker_line_with_part_is_not_intermediate(self):
        # Реплика «**Speaker 1:** Это часть 1…» не делает ответ промежуточной частью (L02/L04).
        no_gate = GOOD.replace("**Speaker 1:** Реестр сверен.", "**Speaker 1:** Это часть 1. Окончательное решение будет в части 2.").rsplit("Подтверди", 1)[0]
        self.assertIn(("error", "последняя строка — не точная фраза гейта"), cs.check_answer(no_gate))

    def test_mode_question_only_is_not_step1(self):
        self.assertIsNone(cs.check_answer("Какой режим протокола нужен: OPERATIONS, WIKI или HYBRID?"))

    def test_protocol_after_preface(self):
        text = "Понял.\nСоставляю протокол по просьбе.\nСразу без очистки.\nРежим: OPERATIONS\nОчистка не подтверждена: протокол составлен без проверки очистки пользователем.\n| Задача | Тип | Owner | Срок |"
        self.assertIsNone(cs.check_answer(text))

    def test_protocol_answer_skipped(self):
        self.assertIsNone(cs.check_answer("Режим: OPERATIONS\nОчистка не подтверждена: протокол составлен без проверки очистки пользователем.\n"))
        # Поле шапки шага 1 не делает ответ протоколом.
        self.assertEqual(cs.check_answer(GOOD.replace("Дата: TBU", "Дата: TBU\nРежим протокола: OPERATIONS")), [])

    def test_main_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "S14-1.md").write_text(raw(GOOD), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cs.main([d]), 0)
            (Path(d) / "S14-2.md").write_text(raw(GOOD.replace("### Вырезано", "### Правки")), encoding="utf-8")
            with redirect_stdout(out):
                self.assertEqual(cs.main([d]), 1)
            self.assertIn("S14-2.md: нет разделов: Вырезано", out.getvalue())
            (Path(d) / "S14-2.md").unlink()
            (Path(d) / "S14-x1.md").write_text(raw(GOOD.replace("### Вырезано", "### Правки")), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cs.main([d]), 0)
            self.assertIn("вне счёта (нарушение):", out.getvalue())
            self.assertIn("Проверено ответов шага 1: 1;", out.getvalue())

    def test_skill_template_matches_script(self):
        # Шаблон в навыке и проверка — одни и те же пять заголовков и одна фраза гейта.
        text = SKILL.read_text(encoding="utf-8")
        step1 = text.split("## ШАГ 1", 1)[1].split("### 1. Шапка встречи", 1)[0]
        block = re.search(r"```markdown\n(.*?)```", step1, re.S).group(1)
        self.assertEqual(re.findall(r"^### (.+)$", block, re.M), cs.HEADINGS)
        self.assertEqual([l for l in block.splitlines() if l.strip()][-1], cs.GATE)
        self.assertIn("Тема: <тема или TBU>", block)
        self.assertIn("Режим протокола:", block)
        for form in ("«Ничего не удалено.»", "«Подозрительных мест и вопросов не выявлено»", "под заголовком «Очищенный транскрипт»"):
            self.assertIn(form, step1)
        self.assertIsNone(re.search(r"^Режим: ", block, re.M))
        self.assertIn(cs.GATE, text.split("### Gate", 1)[0].rsplit("В завершении полного шага 1", 1)[1])
        top = text.split("## 1.", 1)[0]
        self.assertIn("все пять разделов", top)
        rules = text.split("## 1.", 1)[1].split("## ", 1)[0]
        self.assertIn("Первый ответ на транскрипт и на первую часть длинного источника — всегда полный шаблон шага 1", rules)
        self.assertIn("все пять разделов шаблона на месте", text.split("### Самопроверка шага 1", 1)[1])


if __name__ == "__main__":
    unittest.main()
