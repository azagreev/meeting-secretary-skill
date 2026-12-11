"""Поведение релизной проверки отчётов регрессии (scripts/check_regression_report.py).

Каждый случай — отчёт, собранный в тесте, и ожидание «принят / отклонён» по критерию
tests/manual-regression.md п. 4. Минимальный отклоняемый вход описан явно, а не угадывается.
"""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from scripts.check_regression_report import check_all, check_report, header_platform, required_runs

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = json.loads((ROOT / "tests/expected/scenarios.json").read_text(encoding="utf-8"))
VERSION = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
FULL = required_runs(EXPECTED, VERSION, "full")
CRIT = required_runs(EXPECTED, VERSION, "critical")
CATALOG = set(EXPECTED["scenarios"])
SHA = "a" * 64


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

    def test_star_and_padding_are_accepted(self):
        text = table(passing(FULL), star=CRIT).replace(f"| {OTHER} | 1/1 |", f"|  {OTHER}  |  1/1  |")
        self.assertEqual(check_report(text, FULL, CATALOG), [])

    def test_critical_mode_needs_only_critical(self):
        self.assertEqual(self.errors(passing(CRIT), CRIT), [])
        self.assertTrue(self.errors({k: v for k, v in passing(CRIT).items() if k != CRITICAL}, CRIT))
        self.assertTrue(self.errors(passing(CRIT) | {OTHER: "0/1"}, CRIT))

    def test_changed_in_previous_version_falls_back(self):
        sid = next(k for k, v in EXPECTED["scenarios"].items() if v.get("changed_in") and not v.get("focus") and not v.get("critical"))
        self.assertEqual(required_runs(EXPECTED, VERSION, "full")[sid], EXPECTED["release"]["runs"]["focus"])
        self.assertEqual(required_runs(EXPECTED, "99.0.0", "full")[sid], EXPECTED["release"]["runs"]["other"])

    def test_header_matching(self):
        self.assertEqual(header_platform(f"# Регрессия {VERSION} — Codex, GPT-6, 2026-12-12", VERSION), "Codex")
        for head in (f"# Регрессия {VERSION}0 — Codex, GPT-6", f"# Регрессия {VERSION}.1 — Codex, GPT-6",
                     f"# Регрессия {VERSION}-rc1 — Codex, GPT-6", f"# Регрессия {VERSION}", f"# Регрессия v{VERSION} — Codex, GPT-6",
                     f"# Регрессия {VERSION} — Codex"):
            with self.subTest(head=head):
                self.assertIsNone(header_platform(head, VERSION))


class CheckAllTests(unittest.TestCase):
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
        (self.reg / "chatgpt.md").write_text(report("ChatGPT", passing(CRIT)), encoding="utf-8")
        raw = self.reg / "raw" / VERSION / "codex"
        raw.mkdir(parents=True)
        for sid in CRIT:
            for n in range(1, FULL[sid] + 1):
                (raw / f"{sid}-{n}.md").write_text("ответ", encoding="utf-8")

    def run_check(self):
        return check_all(self.root, VERSION, self.sums)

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

    def test_repository_without_report_is_blocked(self):
        self.assertTrue(check_all(ROOT, "99.0.0"))


if __name__ == "__main__":
    unittest.main()
