"""Поведение релизной проверки отчётов регрессии (scripts/check_regression_report.py).

Каждый случай — отчёт, собранный в тесте, и ожидание «принят / отклонён» по критерию
tests/manual-regression.md п. 4. Минимальный отклоняемый вход описан явно, а не угадывается.
"""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import contextlib
import io
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_regression_report import check_all, check_report, header_platform, main, plugin_sha, required_runs

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = json.loads((ROOT / "tests/expected/scenarios.json").read_text(encoding="utf-8"))
VERSION = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
FULL = required_runs(EXPECTED, VERSION, "full")
CRIT = required_runs(EXPECTED, VERSION, "critical")
CHATGPT = required_runs(EXPECTED, VERSION, EXPECTED["release"]["platforms"]["ChatGPT"])
CATALOG = set(EXPECTED["scenarios"])
SHA = "a" * 64
RAW_ANSWER = "Полный ответ модели по сценарию: очистка, вопросы шага 1 и финальная фраза.\n"


def table(counts, star=()):
    rows = ["| ID | Прогоны (прошло/всего) | Наблюдение |", "|---|---|---|"]
    rows += [f"| {'★ ' if sid in star else ''}{sid} | {value} | |" for sid, value in counts.items()]
    return "\n".join(rows) + "\n"


def report(platform, counts, sha=SHA, version=VERSION):
    return f"# Регрессия {version} — {platform}, GPT-6, 2026-12-12\n\nАрхив плагина: sha256 {sha}\n\n" + table(counts)


def passing(required):
    return {sid: f"{n}/{n}" for sid, n in required.items()}


def first(tier_runs):
    return next(sid for sid, n in FULL.items() if n == tier_runs and not EXPECTED["scenarios"][sid].get("critical"))


CRITICAL = sorted(CRIT)[0]
FOCUS = first(EXPECTED["release"]["runs"]["focus"])
OTHER = first(EXPECTED["release"]["runs"]["other"])


class CheckReportTests(unittest.TestCase):
    def errors(self, counts, required=FULL):
        return check_report(table(counts), required, CATALOG)

    def test_minimal_passing_report(self):
        self.assertEqual(self.errors(passing(FULL)), [])

    def test_more_runs_than_required_pass(self):
        counts = passing(FULL) | {CRITICAL: "10/10"}
        self.assertEqual(self.errors(counts), [])

    def test_one_run_everywhere_is_rejected(self):
        errors = self.errors({sid: "1/1" for sid in FULL})
        self.assertTrue(any(e.startswith(f"{CRITICAL}: прогонов 1") for e in errors))
        self.assertTrue(any(e.startswith(f"{FOCUS}: прогонов 1") for e in errors))
        self.assertFalse(any(e.startswith(f"{OTHER}:") for e in errors))

    def test_below_threshold_or_failed_runs_are_rejected(self):
        for value in ("4/5", "3/5", "3/3", "0/0", "6/5"):
            with self.subTest(value=value):
                self.assertTrue(self.errors(passing(FULL) | {CRITICAL: value}))
        for value in ("2/2", "2/3"):
            with self.subTest(value=value):
                self.assertTrue(self.errors(passing(FULL) | {FOCUS: value}))

    def test_malformed_rows_are_rejected(self):
        bad = {
            "missing row": {k: v for k, v in passing(FULL).items() if k != OTHER},
            "word instead of counts": passing(FULL) | {OTHER: "PASS"},
            "unknown id": passing(FULL) | {"G99": "1/1"},
        }
        for name, counts in bad.items():
            with self.subTest(name):
                self.assertTrue(self.errors(counts))

    def test_duplicates_are_not_summed(self):
        text = table(passing(FULL)) + f"| {CRITICAL} | 5/5 | |\n"
        self.assertTrue(check_report(text, FULL, CATALOG))

    def test_second_platform_column_is_rejected(self):
        text = table(passing(FULL)).replace(f"| {OTHER} | 1/1 | |", f"| {OTHER} | 1/1 | 0/1 |")
        self.assertTrue(check_report(text, FULL, CATALOG))

    def test_rows_inside_code_block_are_ignored(self):
        text = "```markdown\n" + table(passing(FULL)) + "```\n"
        self.assertIn(f"{CRITICAL}: нет строки", check_report(text, FULL, CATALOG))

    def test_hidden_rows_do_not_count_and_are_reported(self):
        good = table(passing(FULL))
        hidden = f"| {CRITICAL} | 0/5 | |\n"
        for name, text in {
            "tilde fence": good + "~~~\n" + hidden + "~~~\n",
            "html comment": good + "<!--\n" + hidden + "-->\n",
        }.items():
            with self.subTest(name):
                self.assertTrue(check_report(text, FULL, CATALOG))
        without = table({k: v for k, v in passing(FULL).items() if k != CRITICAL})
        text = without + f"<!-- | {CRITICAL} | 5/5 | -->\n"
        self.assertIn(f"{CRITICAL}: нет строки", check_report(text, FULL, CATALOG))

    def test_comment_opened_after_closed_comment_hides_rows(self):
        text = "<!-- a --> <!--\n" + table(passing(FULL)) + "-->\n"
        self.assertIn(f"{CRITICAL}: нет строки", check_report(text, FULL, CATALOG))

    def test_comment_in_note_cell_is_accepted(self):
        text = table(passing(FULL)).replace(f"| {OTHER} | 1/1 | |", f"| {OTHER} | 1/1 | <!-- заметка --> |")
        self.assertEqual(check_report(text, FULL, CATALOG), [])

    def test_pipeless_rows_are_rejected(self):
        text = table(passing(FULL)) + f"\nID | Прогоны\n---|---\n{CRITICAL} | 0/5\n"
        self.assertTrue(any("без ведущей" in e for e in check_report(text, FULL, CATALOG)))

    def test_counts_cell_must_be_only_counts(self):
        self.assertTrue(self.errors(passing(FULL) | {CRITICAL: "5/5 FAIL"}))

    def test_unicode_line_separator_does_not_split_rows(self):
        text = table(passing(FULL)).replace(f"\n| {OTHER} |", f"\u2028| {OTHER} |")
        self.assertTrue(check_report(text, FULL, CATALOG))

    def test_nested_fence_rows_are_hidden(self):
        text = table({k: v for k, v in passing(FULL).items() if k != CRITICAL}) + f"````markdown\n```\n| {CRITICAL} | 5/5 | |\n```\n````\n"
        errors = check_report(text, FULL, CATALOG)
        self.assertIn(f"{CRITICAL}: нет строки", errors)

    def test_row_in_one_line_comment_is_reported(self):
        text = f"<!-- | {CRITICAL} | 0/5 | -->\n" + table(passing(FULL))
        self.assertTrue(any("внутри блока кода или комментария" in e for e in check_report(text, FULL, CATALOG)))

    def test_unclosed_block_is_rejected(self):
        for opener in ("```\n", "~~~\n", "<!--\n"):
            with self.subTest(opener=opener):
                errors = check_report(table(passing(FULL)) + opener, FULL, CATALOG)
                self.assertIn("незакрытый блок кода или комментарий", errors)

    def test_id_like_rows_in_other_format_are_rejected(self):
        good = table(passing(FULL))
        for row in (f"| **{OTHER}** | 1/1 | |", f"| {OTHER[0]} {OTHER[1:]} | 1/1 | |", "| Г01 | 1/1 | |", f"|{CRITICAL}x | 5/5 | |"):
            with self.subTest(row=row):
                self.assertTrue(check_report(good + row + "\n", FULL, CATALOG))

    def test_star_and_padding_are_accepted(self):
        text = table(passing(FULL), star=CRIT).replace(f"| {OTHER} | 1/1 |", f"|  {OTHER}  |  1/1  |")
        self.assertEqual(check_report(text, FULL, CATALOG), [])

    def test_critical_mode_needs_only_critical(self):
        self.assertEqual(self.errors(passing(CRIT), CRIT), [])
        self.assertTrue(self.errors({k: v for k, v in passing(CRIT).items() if k != CRITICAL}, CRIT))
        self.assertTrue(self.errors(passing(CRIT) | {OTHER: "0/1"}, CRIT))

    def test_changed_in_previous_version_falls_back(self):
        data = json.loads(json.dumps(EXPECTED))
        sid = next(k for k, v in data["scenarios"].items() if not v.get("focus") and not v.get("critical") and not v.get("min_runs"))
        data["scenarios"][sid]["changed_in"] = VERSION
        self.assertEqual(required_runs(data, VERSION, "full")[sid], data["release"]["runs"]["focus"])
        self.assertEqual(required_runs(data, "99.0.0", "full")[sid], data["release"]["runs"]["other"])

    def test_mandatory_mode_covers_stars_and_files(self):
        req = required_runs(EXPECTED, VERSION, "mandatory")
        for sid, case in EXPECTED["scenarios"].items():
            in_set = bool(case.get("critical") or case.get("focus") or case.get("file"))
            self.assertEqual(sid in req, in_set, sid)
            if in_set:
                self.assertEqual(req[sid], FULL[sid], sid)
        star = next(k for k, v in EXPECTED["scenarios"].items() if v.get("focus") and not v.get("critical"))
        self.assertTrue(check_report(table(passing(req) | {star: "1/1"}), req, CATALOG))

    def test_bad_mode_raises(self):
        with self.assertRaises(ValueError):
            required_runs(EXPECTED, VERSION, "partial")

    def test_header_matching(self):
        self.assertEqual(header_platform(f"# Регрессия {VERSION} — Codex, GPT-6, 2026-12-12", VERSION), "Codex")
        self.assertEqual(header_platform(f"# Регрессия {VERSION} — Codex, GPT-6, reasoning high, 2026-12-12", VERSION), "Codex")
        for head in (f"# Регрессия {VERSION} — Codex, GPT-6", f"# Регрессия {VERSION} — Codex, GPT-6, 12.12.2026",
                     f"# Регрессия {VERSION} — Codex, GPT-6, 9999-99-99",
                     f"# Регрессия {VERSION}0 — Codex, GPT-6", f"# Регрессия {VERSION}.1 — Codex, GPT-6",
                     f"# Регрессия {VERSION}-rc1 — Codex, GPT-6", f"# Регрессия {VERSION}", f"# Регрессия v{VERSION} — Codex, GPT-6",
                     f"# Регрессия {VERSION} — Codex"):
            with self.subTest(head=head):
                self.assertIsNone(header_platform(head, VERSION))


class RootCase(unittest.TestCase):
    """Временный корень репозитория с данными релиза и SHA256SUMS."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "tests/expected").mkdir(parents=True)
        shutil.copy(ROOT / "tests/expected/scenarios.json", self.root / "tests/expected/scenarios.json")
        shutil.copy(ROOT / "plugin.json", self.root / "plugin.json")
        self.reg = self.root / "docs/regression"
        self.reg.mkdir(parents=True)
        self.sums = self.root / "SHA256SUMS"
        self.sums.write_text(f"{SHA}  fintech-wb-secretary-{VERSION}.zip\n{'b' * 64}  fintech-wb-secretary-tests-{VERSION}.zip\n")

    def tearDown(self):
        shutil.rmtree(self.root)

    def write_valid(self):
        (self.reg / "codex.md").write_text(report("Codex", passing(FULL)), encoding="utf-8")
        (self.reg / "chatgpt.md").write_text(report("ChatGPT", passing(CHATGPT)), encoding="utf-8")
        raw = self.reg / "raw" / VERSION / "codex"
        raw.mkdir(parents=True)
        for sid in (FULL if RAW_ALL else CRIT):
            for n in range(1, FULL[sid] + 1):
                (raw / f"{sid}-{n}.md").write_text(RAW_ANSWER, encoding="utf-8")

    def run_check(self):
        return check_all(self.root, VERSION, self.sums)


class CheckAllTests(RootCase):
    def test_no_reports_blocks_release(self):
        errors = self.run_check()
        self.assertIn(f"нет отчёта регрессии {VERSION} для Codex", errors)

    def test_valid_set_allows_release(self):
        self.write_valid()
        self.assertEqual(self.run_check(), [])

    def test_missing_platform_blocks(self):
        self.write_valid()
        (self.reg / "chatgpt.md").unlink()
        self.assertIn(f"нет отчёта регрессии {VERSION} для ChatGPT", self.run_check())

    def test_second_bad_report_for_platform_blocks(self):
        self.write_valid()
        (self.reg / "codex-rerun.md").write_text(report("Codex", {sid: "1/1" for sid in FULL}), encoding="utf-8")
        self.assertTrue(self.run_check())

    def test_report_on_other_build_blocks(self):
        self.write_valid()
        (self.reg / "codex.md").write_text(report("Codex", passing(FULL), sha="c" * 64), encoding="utf-8")
        self.assertTrue(any("другом архиве" in e for e in self.run_check()))

    def test_missing_sha_line_blocks(self):
        self.write_valid()
        text = report("Codex", passing(FULL)).replace(f"Архив плагина: sha256 {SHA}\n", "")
        (self.reg / "codex.md").write_text(text, encoding="utf-8")
        self.assertTrue(any("sha256" in e for e in self.run_check()))

    def test_missing_raw_answer_blocks(self):
        self.write_valid()
        (self.reg / "raw" / VERSION / "codex" / f"{CRITICAL}-{FULL[CRITICAL]}.md").unlink()
        self.assertTrue(any(f"{CRITICAL}-{FULL[CRITICAL]}.md" in e for e in self.run_check()))

    def test_unknown_platform_blocks(self):
        self.write_valid()
        (self.reg / "other.md").write_text(report("Claude", passing(FULL)), encoding="utf-8")
        self.assertTrue(any("не входит в release.platforms" in e for e in self.run_check()))

    def test_first_report_bad_second_good_blocks(self):
        self.write_valid()
        (self.reg / "a-codex-first.md").write_text(report("Codex", passing(FULL) | {CRITICAL: "4/5"}), encoding="utf-8")
        self.assertTrue(any(e.startswith("a-codex-first.md") for e in self.run_check()))

    def test_bad_report_sorted_last_blocks(self):
        self.write_valid()
        (self.reg / "zz-codex-last.md").write_text(report("Codex", passing(FULL) | {CRITICAL: "4/5"}), encoding="utf-8")
        self.assertTrue(any(e.startswith("zz-codex-last.md") for e in self.run_check()))

    def test_near_miss_header_blocks(self):
        self.write_valid()
        for head in (f"# Регрессия {VERSION} — Codex, GPT-6", f"# Регрессия v{VERSION} — Codex, GPT-6, 2026-12-12", f"## Регрессия {VERSION}"):
            with self.subTest(head=head):
                (self.reg / "near.md").write_text(head + "\n", encoding="utf-8")
                self.assertTrue(any(e.startswith("near.md: заголовок") for e in self.run_check()))

    def test_other_version_reports_are_ignored(self):
        self.write_valid()
        (self.reg / "old.md").write_text(report("Codex", {"G01": "0/1"}, version="1.2.0"), encoding="utf-8")
        self.assertEqual(self.run_check(), [])

    def test_platform_name_is_case_sensitive(self):
        self.write_valid()
        (self.reg / "codex.md").unlink()
        (self.reg / "codex-lower.md").write_text(report("codex", passing(FULL)), encoding="utf-8")
        errors = self.run_check()
        self.assertTrue(any("«codex» не входит" in e for e in errors))
        self.assertIn(f"нет отчёта регрессии {VERSION} для Codex", errors)

    def test_sha_line_must_be_single_and_visible(self):
        self.write_valid()
        base = report("Codex", passing(FULL))
        line = f"Архив плагина: sha256 {SHA}\n"
        for name, text in {
            "duplicate other sha": base + f"Архив плагина: sha256 {'c' * 64}\n",
            "only inside fence": base.replace(line, "```\n" + line + "```\n"),
            "only inside comment": base.replace(line, "<!-- " + line.strip() + " -->\n"),
            "uppercase hex": base.replace(SHA, SHA.upper()),
            "short sha": base.replace(SHA, SHA[:40]),
        }.items():
            with self.subTest(name):
                (self.reg / "codex.md").write_text(text, encoding="utf-8")
                self.assertTrue(any("sha256" in e for e in self.run_check()))

    def test_bom_report_is_accepted(self):
        self.write_valid()
        (self.reg / "codex.md").write_text(report("Codex", passing(FULL)), encoding="utf-8-sig")
        self.assertEqual(self.run_check(), [])

    def test_non_utf8_report_is_an_error_not_a_crash(self):
        self.write_valid()
        (self.reg / "codex-cp1251.md").write_bytes(report("Codex", passing(FULL)).encode("cp1251"))
        self.assertTrue(any("не в UTF-8" in e for e in self.run_check()))

    def test_raw_answer_length_boundary(self):
        self.write_valid()
        f = self.reg / "raw" / VERSION / "codex" / f"{CRITICAL}-1.md"
        f.write_text("я" * 19, encoding="utf-8")
        self.assertTrue(any("пустой полный ответ" in e for e in self.run_check()))
        f.write_text("я" * 20, encoding="utf-8")
        self.assertEqual(self.run_check(), [])

    def test_missing_raw_of_non_critical_blocks_when_all(self):
        self.write_valid()
        sid = sorted(set(FULL) - set(CRIT))[0]
        path = self.root / "tests/expected/scenarios.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["release"]["raw_answers"] = "all"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        f = self.reg / "raw" / VERSION / "codex" / f"{sid}-1.md"
        f.write_text(RAW_ANSWER, encoding="utf-8")
        self.assertEqual(self.run_check(), [])
        f.unlink()
        self.assertTrue(any(f"нет полного ответа" in e and f"{sid}-1.md" in e for e in self.run_check()))
        data["release"].pop("raw_answers")
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.run_check(), [])

    def test_empty_raw_answer_blocks(self):
        self.write_valid()
        (self.reg / "raw" / VERSION / "codex" / f"{CRITICAL}-1.md").write_text(" \n\n ответ \n", encoding="utf-8")
        self.assertTrue(any("пустой полный ответ" in e for e in self.run_check()))

    def test_missing_archive_in_sums_is_an_error(self):
        self.sums.write_text(f"{'b' * 64}  fintech-wb-secretary-tests-{VERSION}.zip\n")
        self.write_valid()
        with self.assertRaises(SystemExit) as cm:
            plugin_sha(self.sums, VERSION)
        self.assertIn("нет архива плагина", str(cm.exception.code))
        with self.assertRaises(SystemExit):
            self.run_check()

    def test_repository_without_report_is_blocked(self):
        # В репозитории нет прошедшего отчёта на эту сборку (sha из теста) — релиз заблокирован.
        self.assertTrue(check_all(ROOT, VERSION, self.sums))

    def test_main_exit_codes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--root", str(self.root), "--sums", str(self.sums)]), 1)
            self.write_valid()
            self.assertEqual(main(["--root", str(self.root), "--sums", str(self.sums)]), 0)
        self.assertIn("релиз разрешён", out.getvalue())

    def test_main_requires_sums(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            main(["--root", str(self.root)])
        self.assertNotEqual(cm.exception.code, 0)


PREV = EXPECTED["release"].get("carry_over_from")
RERUN = set(EXPECTED["release"].get("rerun_series", []))
NO_STAR_CARRY = EXPECTED["release"].get("carry_star", False) is not True
RAW_ALL = EXPECTED["release"].get("raw_answers") == "all"
CHANGED = {sid for sid, v in EXPECTED["scenarios"].items()
           if v.get("changed_in") == VERSION or sid[0] in RERUN or sid in RERUN or (NO_STAR_CARRY and (v.get("critical") or v.get("focus")))}
BOOSTED = sorted(sid for sid, v in EXPECTED["scenarios"].items() if v.get("min_runs"))


@unittest.skipUnless(PREV, "перенос не настроен в release.carry_over_from")
class CarryOverTests(RootCase):
    changed = CHANGED

    def unchange_critical(self):
        """Во временных данных один critical-сценарий объявить неизменённым, чтобы проверить его перенос."""
        sid = sorted(k for k in CRIT if k[0] not in RERUN)[0]
        path = self.root / "tests/expected/scenarios.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["scenarios"][sid].pop("changed_in", None)
        data["release"]["carry_star"] = True
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.changed = CHANGED - {sid}
        return sid

    def write_carry(self, prev_counts=None, rows=None):
        """Прошлый отчёт Codex (все прошли по порогу текущей версии) и новый: перенос для неизменённых."""
        prev = prev_counts or passing(FULL)
        (self.reg / "prev-codex.md").write_text(report("Codex", prev, version=PREV), encoding="utf-8")
        counts = rows or {sid: (f"{n}/{n}" if sid in self.changed else f"перенос {PREV}") for sid, n in FULL.items()}
        (self.reg / "codex.md").write_text(report("Codex", counts), encoding="utf-8")
        (self.reg / "chatgpt.md").write_text(report("ChatGPT", passing(CHATGPT)), encoding="utf-8")
        for sid in (FULL if RAW_ALL else CRIT):
            if sid not in CRIT and sid not in self.changed and counts.get(sid, "").startswith("перенос"):
                continue
            ver = VERSION if sid in self.changed or not counts.get(sid, "").startswith("перенос") else PREV
            raw = self.reg / "raw" / ver / "codex"
            raw.mkdir(parents=True, exist_ok=True)
            for n in range(1, FULL[sid] + 1):
                (raw / f"{sid}-{n}.md").write_text(RAW_ANSWER, encoding="utf-8")

    def test_carry_over_accepted(self):
        self.write_carry()
        self.assertEqual(self.run_check(), [])

    def test_changed_scenario_cannot_be_carried(self):
        sid = sorted(CHANGED)[0]
        rows = {k: (f"перенос {PREV}" if k == sid or k not in self.changed else f"{n}/{n}") for k, n in FULL.items()}
        self.write_carry(rows=rows)
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_failed_in_previous_cannot_be_carried(self):
        sid = sorted(set(FULL) - self.changed)[0]
        self.write_carry(prev_counts=passing(FULL) | {sid: f"{FULL[sid] - 1}/{FULL[sid]}" if FULL[sid] > 1 else "0/1"})
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_too_few_previous_runs_cannot_be_carried(self):
        sid = self.unchange_critical()
        self.write_carry(prev_counts=passing(FULL) | {sid: "1/1"})
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_no_previous_report_no_carry(self):
        self.write_carry()
        (self.reg / "prev-codex.md").unlink()
        self.assertTrue(any("перенос" in e for e in self.run_check()))

    def test_previous_report_of_other_platform_does_not_count(self):
        self.write_carry()
        text = (self.reg / "prev-codex.md").read_text(encoding="utf-8").replace("— Codex,", "— ChatGPT,", 1)
        (self.reg / "prev-codex.md").write_text(text, encoding="utf-8")
        self.assertTrue(any(e.startswith("codex.md:") and "перенос" in e for e in self.run_check()))

    @unittest.skipUnless(RERUN, "нет rerun_series")
    def test_rerun_series_cannot_be_carried(self):
        sid = next(k for k in sorted(FULL) if k[0] in RERUN and EXPECTED["scenarios"][k].get("changed_in") != VERSION)
        rows = {k: (f"перенос {PREV}" if k == sid or k not in self.changed else f"{n}/{n}") for k, n in FULL.items()}
        self.write_carry(rows=rows)
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_rerun_id_cannot_be_carried(self):
        # Отдельный ID в rerun_series (сосед по group вне названных серий) запрещает перенос только ему.
        sid = sorted(set(FULL) - self.changed)[0]
        path = self.root / "tests/expected/scenarios.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["release"]["rerun_series"] = [*data["release"].get("rerun_series", []), sid]
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.write_carry()
        errors = self.run_check()
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in errors), errors)
        self.assertEqual([e for e in errors if not e.startswith(f"codex.md: {sid}:") and f"/{sid}-" not in e], [])

    def test_star_cannot_be_carried_when_carry_star_false(self):
        sid = self.unchange_critical()
        path = self.root / "tests/expected/scenarios.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["release"]["carry_star"] = False
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.write_carry()
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_star_cannot_be_carried_without_carry_star_key(self):
        # Отсутствие ключа — запрет: иначе удаление одной строки из данных разрешило бы перенос ★.
        sid = self.unchange_critical()
        path = self.root / "tests/expected/scenarios.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["release"].pop("carry_star", None)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.write_carry()
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_carry_needs_same_model(self):
        self.write_carry()
        text = (self.reg / "prev-codex.md").read_text(encoding="utf-8").replace("GPT-6", "GPT-5", 1)
        (self.reg / "prev-codex.md").write_text(text, encoding="utf-8")
        self.assertTrue(any(e.startswith("codex.md:") and "перенос" in e for e in self.run_check()))

    def test_previous_report_needs_sha_line(self):
        self.write_carry()
        text = (self.reg / "prev-codex.md").read_text(encoding="utf-8").replace("Архив плагина:", "Архив:", 1)
        (self.reg / "prev-codex.md").write_text(text, encoding="utf-8")
        self.assertTrue(any(e.startswith("codex.md:") and "перенос" in e for e in self.run_check()))

    def test_critical_mode_platform_cannot_carry(self):
        sid = self.unchange_critical()
        self.write_carry()
        (self.reg / "prev-chatgpt.md").write_text(report("ChatGPT", passing(CHATGPT), version=PREV), encoding="utf-8")
        (self.reg / "chatgpt.md").write_text(report("ChatGPT", passing(CHATGPT) | {sid: f"перенос {PREV}"}), encoding="utf-8")
        self.assertTrue(any(e.startswith(f"chatgpt.md: {sid}: перенос") for e in self.run_check()))

    def test_carry_row_with_counts_is_rejected(self):
        self.write_carry()
        sid = sorted(set(FULL) - self.changed)[0]
        text = (self.reg / "codex.md").read_text(encoding="utf-8").replace(f"| {sid} | перенос {PREV} | |", f"| {sid} | перенос {PREV} | 0/1 |")
        (self.reg / "codex.md").write_text(text, encoding="utf-8")
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: в строке переноса") for e in self.run_check()))

    def test_second_report_with_fresh_runs_needs_fresh_raw(self):
        sid = self.unchange_critical()
        self.write_carry()
        fresh = {k: (f"{n}/{n}" if k in self.changed or k == sid else f"перенос {PREV}") for k, n in FULL.items()}
        (self.reg / "codex-b.md").write_text(report("Codex", fresh), encoding="utf-8")
        self.assertTrue(any(f"raw/{VERSION}/codex/{sid}-1.md" in e for e in self.run_check()))

    def chain(self, changed_in=None):
        """Прошлый отчёт переносит сценарий из ещё более ранней версии 0.9.0, где тот прошёл."""
        sid = sorted(set(FULL) - self.changed - set(CRIT))[0]
        if changed_in:
            path = self.root / "tests/expected/scenarios.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["scenarios"][sid]["changed_in"] = changed_in
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.write_carry()
        prev = passing(FULL) | {sid: "перенос 0.9.0"}
        (self.reg / "prev-codex.md").write_text(report("Codex", prev, version=PREV), encoding="utf-8")
        (self.reg / "older-codex.md").write_text(report("Codex", passing(FULL), version="0.9.0"), encoding="utf-8")
        return sid

    def test_carry_chain_is_resolved(self):
        self.chain()
        self.assertEqual(self.run_check(), [])

    def test_carry_chain_broken_by_change_after_source(self):
        sid = self.chain(changed_in=PREV)
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_carry_chain_needs_older_report(self):
        sid = self.chain()
        (self.reg / "older-codex.md").unlink()
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_duplicate_row_in_previous_report_blocks_carry(self):
        sid = sorted(set(FULL) - self.changed - set(CRIT))[0]
        self.write_carry()
        text = (self.reg / "prev-codex.md").read_text(encoding="utf-8")
        row = f"| {sid} | {FULL[sid]}/{FULL[sid]} | |"
        text = text.replace(row, f"| {sid} | перенос 0.9.0 | |\n" + row)
        (self.reg / "prev-codex.md").write_text(text, encoding="utf-8")
        (self.reg / "older-codex.md").write_text(report("Codex", passing(FULL) | {sid: "0/1"}, version="0.9.0"), encoding="utf-8")
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_earliest_source_counts_for_changed_in(self):
        sid = self.chain(changed_in=PREV)
        (self.reg / "prev-codex-b.md").write_text(report("Codex", passing(FULL), version=PREV), encoding="utf-8")
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: перенос") for e in self.run_check()))

    def test_carried_critical_raw_from_source_version(self):
        sid = self.unchange_critical()
        self.write_carry()
        prev = passing(FULL) | {sid: "перенос 0.9.0"}
        (self.reg / "prev-codex.md").write_text(report("Codex", prev, version=PREV), encoding="utf-8")
        (self.reg / "older-codex.md").write_text(report("Codex", passing(FULL), version="0.9.0"), encoding="utf-8")
        errors = self.run_check()
        self.assertTrue(any(f"raw/0.9.0/codex/{sid}-1.md" in e for e in errors))
        raw = self.reg / "raw" / "0.9.0" / "codex"
        raw.mkdir(parents=True)
        for n in range(1, FULL[sid] + 1):
            (raw / f"{sid}-{n}.md").write_text(RAW_ANSWER, encoding="utf-8")
        self.assertEqual(self.run_check(), [])

    def test_carry_from_other_version_is_malformed(self):
        sid = sorted(set(FULL) - self.changed)[0]
        rows = {k: (f"{n}/{n}" if k in self.changed else f"перенос {PREV}") for k, n in FULL.items()} | {sid: "перенос 0.9.0"}
        self.write_carry(rows=rows)
        self.assertTrue(any(e.startswith(f"codex.md: {sid}: вместо") for e in self.run_check()))

    def test_carried_critical_needs_previous_raw_answers(self):
        sid = self.unchange_critical()
        self.write_carry()
        self.assertEqual(self.run_check(), [])
        (self.reg / "raw" / PREV / "codex" / f"{sid}-1.md").unlink()
        self.assertTrue(any(f"raw/{PREV}/codex/{sid}-1.md" in e for e in self.run_check()))


@unittest.skipUnless(BOOSTED, "нет сценариев с min_runs")
class MinRunsTests(unittest.TestCase):
    def test_min_runs_raise_threshold(self):
        sid = BOOSTED[0]
        need = EXPECTED["scenarios"][sid]["min_runs"]
        self.assertEqual(FULL[sid], max(need, EXPECTED["release"]["runs"]["critical"]))
        self.assertTrue(check_report(table(passing(FULL) | {sid: "5/5"}), FULL, CATALOG))
        self.assertEqual(check_report(table(passing(FULL) | {sid: f"{need}/{need}"}), FULL, CATALOG), [])


if __name__ == "__main__":
    unittest.main()
