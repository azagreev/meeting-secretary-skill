"""Проверки инструкций для агентов на бустеры.

Зачем: современные модели реагируют на системный промпт без усилителей;
«ВАЖНО», «СТРОГО», капслок — некалиброванный сигнал усилия, который
раздувает работу без пользы. Вместо бустера правило должно говорить,
когда оно действует и зачем. Источник и наши уточнения — раздел
«Как мы пишем инструкции» в AGENTS.md.

Инструкции для агентов (AGENTS.md, CLAUDE.md, методология) — жёсткая
проверка. SKILL.md и references/ исполняет и GPT, на котором эффект
не измерен, поэтому по ним только предупреждение: убирать бустеры из
навыка можно лишь с регрессией на целевых моделях.
"""
import re
import tempfile
import unittest
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STRICT = [ROOT / "AGENTS.md", ROOT / "CLAUDE.md", ROOT / "tests/METHODOLOGY.md"]
ADVISORY = [ROOT / "skills/meeting-secretary/SKILL.md", *sorted((ROOT / "skills/meeting-secretary/references").glob("*.md"))]

BOOSTERS = re.compile(
    r"(?<![^\W_])(ВАЖНО|ОЧЕНЬ ВАЖНО|ОБЯЗАТЕЛЬНО|СТРОГО|КРИТИЧНО|КРИТИЧЕСКИ|НИКОГДА|ВСЕГДА|ЗАПРЕЩЕНО"
    r"|IMPORTANT|MUST|CRITICAL|NEVER|ALWAYS)(?![^\W_])"
)


def booster_hits(path):
    hits = []
    in_code = False
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        for m in BOOSTERS.finditer(re.sub(r"`[^`]*`", "", line)):
            try:
                name = path.relative_to(ROOT)
            except ValueError:
                name = path.name
            hits.append(f"{name}:{n}: {m.group(0)}")
    return hits


class AgentInstructionTests(unittest.TestCase):
    def test_no_boosters_in_agent_instructions(self):
        for p in STRICT:
            self.assertTrue(p.exists(), p)
        hits = [h for p in STRICT for h in booster_hits(p)]
        self.assertEqual(hits, [], "Замените бустер причиной и условием применения правила")

    def test_boosters_in_skill_are_reported(self):
        hits = [h for p in ADVISORY if p.exists() for h in booster_hits(p)]
        if hits:
            warnings.warn("Бустеры в навыке (правка только с регрессией на целевых моделях):\n" + "\n".join(hits))

    def test_detector_catches_boosters(self):
        with tempfile.TemporaryDirectory() as d:
            sample = Path(d) / "probe.md"
            sample.write_text("Это ВАЖНО.\nIMPORTANT: x\n`ВСЕГДА` в коде\nобычное слово важно\n_НИКОГДА_\n", encoding="utf-8")
            self.assertEqual(len(booster_hits(sample)), 3)


if __name__ == "__main__":
    unittest.main()
