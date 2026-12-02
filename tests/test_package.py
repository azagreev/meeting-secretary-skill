"""Static tests only: packaging and instruction-contract assertions."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import unittest
from venv import EnvBuilder
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.build import build, collect, identity
from scripts.generate_long_fixture import generate

SKILL = ROOT / "skills/meeting-secretary/SKILL.md"
REFS = SKILL.parent / "references"
REQUIRED_STAGE_REFERENCES = (
    "meeting-context.md",
    "transcript-cleaning.md",
    "protocol-formats.md",
    "output-and-export.md",
    "quality-control.md",
)
GATE = "Подтверди карту спикеров и правки (или укажи исправления) — после твоего „ок“ соберу протокол."
GATE_AWAITING_MODE = "Подтверди карту спикеров и правки (или укажи исправления). Режим протокола можно выбрать в том же ответе или после подтверждения."
FINISH = "Протокол готов. Самопроверка пройдена."

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

class PackageTests(unittest.TestCase):
    def test_manifests(self):
        root = read_json(ROOT / "plugin.json")
        codex = read_json(ROOT / ".codex-plugin/plugin.json")
        self.assertEqual(root["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
        self.assertEqual((root["name"], root["version"]), (codex["name"], codex["version"]))
        self.assertEqual(identity(), (root["name"], root["version"]))
        self.assertNotIn("mcpServers", root)
        interface = root["extensions"]["com.openai"]["interface"]
        self.assertEqual(interface, codex["interface"])
        self.assertLessEqual(len(interface["shortDescription"]), 30)
        for field in ("logo", "composerIcon"):
            p = (ROOT / interface[field]).resolve()
            self.assertTrue(p.is_relative_to(ROOT))
            self.assertTrue(p.is_file())
            self.assertTrue(ET.parse(p).getroot().tag.endswith("svg"))

    def test_skill_frontmatter(self):
        text = SKILL.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        meta = yaml.safe_load(text.split("---\n", 2)[1])
        self.assertEqual(meta["name"], SKILL.parent.name)
        self.assertIsInstance(meta["description"], str)
        self.assertTrue(meta["description"].strip())

    def test_local_references(self):
        skill_links = re.findall(r"(?<!!)\[[^\]\n]+\]\(([^)\s]+)\)", SKILL.read_text(encoding="utf-8"))
        skill_targets = {link.split("#", 1)[0] for link in skill_links}
        for filename in REQUIRED_STAGE_REFERENCES:
            with self.subTest(reference=filename):
                self.assertIn(f"references/{filename}", skill_targets)
        for md in [SKILL, *REFS.glob("*.md")]:
            for link in re.findall(r"\]\(([^)]+)\)", md.read_text(encoding="utf-8")):
                if link.startswith(("http://", "https://", "#")):
                    continue
                path = (md.parent / link.split("#")[0]).resolve()
                self.assertTrue(path.is_relative_to(ROOT), link)
                self.assertTrue(path.exists(), f"{md}: {link}")

    def test_contract_markers(self):
        text = SKILL.read_text(encoding="utf-8")
        for gate in (GATE, GATE_AWAITING_MODE):
            self.assertIn(gate, text.splitlines())
        for token in ("AWAITING_CONFIRMATION", "CONFIRMED_AWAITING_MODE", "OPERATIONS", "WIKI", "HYBRID", "TBU", "не определён", "⚠️", "таймкоды", "трассировку", "неразборчиво"):
            self.assertIn(token, text)
        self.assertIn("references/quality-control.md", text)
        self.assertIn("references/protocol-formats.md", text)
        formats = (REFS / "protocol-formats.md").read_text(encoding="utf-8").splitlines()
        self.assertIn(FINISH, formats)
        for mode in ("OPERATIONS", "WIKI", "HYBRID"):
            self.assertIn(f"Режим: {mode}", formats)
        self.assertIn("references/meeting-context.md", text)
        self.assertIn("AWAITING_CONTEXT_CONFIRMATION", text)

    def test_fixture_coverage(self):
        cases = read_json(ROOT / "tests/fixtures/scenarios.json")
        exp = read_json(ROOT / "tests/expected/scenarios.json")
        ids = [case["id"] for case in cases["scenarios"]]
        catalog = set(re.findall(r"^\| ([GSNDLF]\d\d) \|", (REFS / "acceptance-tests.md").read_text(encoding="utf-8"), re.M))
        self.assertTrue(cases["synthetic"])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), catalog)
        self.assertEqual(set(ids), set(exp["scenarios"]))
        _, version = identity()
        self.assertEqual(cases["version"], version)
        self.assertEqual(exp["version"], version)
        for case in cases["scenarios"]:
            case_id = case["id"]
            expected = exp["scenarios"][case_id]
            variants = case.get("variants", {})
            expected_variants = expected.get("variants", {})
            with self.subTest(scenario=case_id):
                self.assertIsInstance(variants, dict)
                self.assertIsInstance(expected_variants, dict)
                self.assertEqual(set(variants), set(expected_variants))
                if case_id in {"G03", "F08"}:
                    self.assertEqual(set(variants), {"operations", "wiki", "hybrid"})
                    self.assertEqual(len({variant["turns"][0] for variant in variants.values()}), 3)
                for name, variant in [(None, case), *variants.items()]:
                    with self.subTest(variant=name):
                        turns = variant["turns"]
                        self.assertIsInstance(turns, list)
                        self.assertTrue(turns)
                        self.assertTrue(all(isinstance(turn, str) and turn.strip() for turn in turns))
                        attachments = variant.get("attachments", [])
                        if case_id == "G07" and name == "attachment_cross_meeting":
                            self.assertEqual(
                                [(file["turn"], file["name"]) for file in attachments],
                                [(4, "asr.txt")],
                            )
                        for attachment in attachments:
                            turn = attachment["turn"]
                            self.assertIsInstance(turn, int)
                            self.assertGreaterEqual(turn, 1)
                            self.assertLessEqual(turn, len(turns))
                            self.assertTrue(attachment["name"].strip())
                            self.assertTrue(attachment["text"].strip())
                            self.assertNotIn(attachment["text"], turns[turn - 1])
                        output = expected if name is None else expected_variants[name]
                        criteria = output["criteria"]
                        self.assertIsInstance(criteria, str)
                        self.assertTrue(criteria.strip())

    def test_long_fixture(self):
        text = generate()
        self.assertGreater(len(text), 60000)
        self.assertLess(text.index("START"), text.index("MIDDLE"))
        self.assertLess(text.index("MIDDLE"), text.index("END"))

    def test_workflow_yaml(self):
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            data = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
            self.assertIn("on", data)
            self.assertIn("jobs", data)
        ci = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
        release = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertIn("push", ci["on"])
        self.assertIn("pull_request", ci["on"])
        self.assertIn("workflow_dispatch", release["on"])
        self.assertNotIn("push", release["on"])

    def test_build_archives(self):
        with tempfile.TemporaryDirectory() as d:
            a, b, sums = build(out=Path(d) / "a")
            a2, b2, _ = build(out=Path(d) / "b")
            self.assertEqual(a.read_bytes(), a2.read_bytes())
            self.assertEqual(b.read_bytes(), b2.read_bytes())
            name, _ = identity()
            with ZipFile(a) as z:
                self.assertIsNone(z.testzip())
                entries = collect(ROOT, ["plugin.json", ".codex-plugin/plugin.json", "assets", "skills"])
                self.assertEqual(z.namelist(), [f"{name}/{r}" for r in entries])
                skill_entry = f"{name}/{SKILL.relative_to(ROOT).as_posix()}"
                skill_entries = [entry for entry in z.namelist() if PurePosixPath(entry).name == "SKILL.md"]
                self.assertEqual(skill_entries, [skill_entry])
                for filename in REQUIRED_STAGE_REFERENCES:
                    with self.subTest(reference=filename):
                        self.assertIn(f"{name}/{REFS.relative_to(ROOT).as_posix()}/{filename}", z.namelist())
                for rel in entries:
                    self.assertEqual(z.read(f"{name}/{rel}"), (ROOT / rel).read_bytes())
                    self.assertNotIn("..", PurePosixPath(rel).parts)
            with ZipFile(b) as z:
                self.assertIsNone(z.testzip())
                self.assertIn("tests/fixtures/scenarios.json", z.namelist())
                self.assertIn("tests/expected/scenarios.json", z.namelist())
                self.assertIn("docs/acceptance/meeting-secretary-1.1.0.md", z.namelist())
                self.assertIn("skills/meeting-secretary/scripts/validate_protocol.py", z.namelist())
                self.assertNotIn("plugin.json", z.namelist())
            for line in sums.read_text(encoding="utf-8").splitlines():
                digest, filename = line.split("  ", 1)
                self.assertEqual(digest, hashlib.sha256((sums.parent / filename).read_bytes()).hexdigest())

    def test_packaged_validator_runs_in_an_empty_venv(self):
        markdown = (
            "Режим: WIKI\n\n## 1. Executive Summary\n"
            "<https://example.org/public-reference>\n\n"
            "> ```markdown\n> ## Буквальный текст\n> ```\n\n"
            "## 2. Общая картина\n\n## 3. Правила и нюансы\n\n"
            "## 4. Термины\n\n## 5. Открытые вопросы для Wiki\n\n"
            + FINISH + "\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            venv_dir = folder / "venv"
            EnvBuilder(with_pip=False).create(venv_dir)
            python = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            plugin_zip, tests_zip, _ = build(out=folder)
            name, _ = identity()
            for archive, prefix in ((plugin_zip, name), (tests_zip, "")):
                with self.subTest(archive=archive.name):
                    extracted = folder / archive.stem
                    with ZipFile(archive) as bundle:
                        bundle.extractall(extracted)
                    validator = extracted / prefix / "skills/meeting-secretary/scripts/validate_protocol.py"
                    draft = extracted / "protocol.md"
                    for case, status, error in (
                        (markdown, 0, ""),
                        (markdown.replace("## 2.", "> Заголовок\n> ===\n\n## 2."), 1, "разделы"),
                        (None, 2, "protocol.md"),
                    ):
                        if case is None:
                            draft.unlink()
                        else:
                            draft.write_text(case, encoding="utf-8")
                        result = subprocess.run(
                            [str(python), "-B", str(validator), "--mode", "WIKI", "--require-self-check", str(draft)],
                            cwd=extracted,
                            env={**os.environ, "PYTHONPATH": "", "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8"},
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            check=False,
                        )
                        self.assertEqual(result.returncode, status, result.stderr)
                        if error:
                            self.assertIn(error, result.stderr)
                        else:
                            self.assertEqual(result.stderr, "")

if __name__ == "__main__":
    unittest.main()
