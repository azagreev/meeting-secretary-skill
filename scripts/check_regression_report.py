"""Проверка отчётов ручной регрессии перед релизом.

Единственный источник порогов и требований — tests/expected/scenarios.json:
  "release": {"runs": {"critical": 5, "focus": 3, "other": 1},
              "platforms": {"Codex": "full", "ChatGPT": "critical"}}
  у сценария: "critical": true | "focus": true (★) | "changed_in": "<версия>" (новый или изменённый).

Отчёт — Markdown в docs/regression/ с первой строкой
  # Регрессия <версия> — <платформа>, <модель>, <дата>
строкой «Архив плагина: sha256 <64 hex>» и таблицей `| ID | прошло/всего | … |`.
Режим платформы full — все сценарии каталога по порогам; critical — каждый critical-сценарий хотя бы один раз.
Для платформ в режиме full полные ответы critical-сценариев лежат в
docs/regression/raw/<версия>/<платформа в нижнем регистре>/<ID>-<n>.md.

Использование: python scripts/check_regression_report.py [--root .] [--version X.Y.Z] [--sums dist/SHA256SUMS]
Код возврата 0 — релиз разрешён, 1 — нет; ошибки печатаются построчно.
"""
import argparse
import json
import pathlib
import re
import sys

ROW = re.compile(r"^\|\s*(?:★\s*)?\**([GSNDLF]\d\d)\**\s*\|(.*)$")
RUNS = re.compile(r"\s*(\d+)/(\d+)\s*")
SHA = re.compile(r"^Архив плагина: sha256 ([0-9a-f]{64})\s*$", re.M)


def header_platform(first_line, version):
    """Платформа из первой строки отчёта этой версии или None."""
    m = re.match(rf"# Регрессия {re.escape(version)} — ([^,]+),\s*\S", first_line)
    return m.group(1).strip() if m else None


def tier(case, version):
    if case.get("critical"):
        return "critical"
    if case.get("focus") or case.get("changed_in") == version:
        return "focus"
    return "other"


def required_runs(expected, version, mode="full"):
    """Минимальное число прогонов по ID для режима платформы."""
    runs = expected["release"]["runs"]
    scenarios = expected["scenarios"]
    if mode == "critical":
        return {sid: 1 for sid, case in scenarios.items() if case.get("critical")}
    if mode != "full":
        raise ValueError(f"неизвестный режим платформы: {mode}")
    return {sid: runs[tier(case, version)] for sid, case in scenarios.items()}


def check_report(text, required, catalog):
    """Ошибки отчёта; пустой список — отчёт проходит."""
    errors, seen, fenced = [], {}, False
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        m = None if fenced else ROW.match(line)
        if not m:
            continue
        sid, cells = m.group(1), m.group(2).split("|")
        if sid in seen:
            errors.append(f"{sid}: повтор строки (строки {seen[sid]} и {n})")
            continue
        seen[sid] = n
        if sid not in catalog:
            errors.append(f"{sid}: нет в каталоге сценариев")
            continue
        r = RUNS.fullmatch(cells[0])
        if not r:
            errors.append(f"{sid}: вместо «прошло/всего» — «{cells[0].strip()}»")
            continue
        passed, total = map(int, r.groups())
        if total == 0 or passed != total:
            errors.append(f"{sid}: прошло {passed} из {total}")
        if total < required.get(sid, 0):
            errors.append(f"{sid}: прогонов {total}, нужно {required[sid]}")
        if any(RUNS.fullmatch(c) for c in cells[1:]):
            errors.append(f"{sid}: больше одного столбца n/n — одна платформа на отчёт")
    errors += [f"{sid}: нет строки" for sid in sorted(set(required) - set(seen))]
    return errors


def plugin_sha(sums_path, version):
    for line in pathlib.Path(sums_path).read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        if name.strip() == f"fintech-wb-secretary-{version}.zip":
            return digest.strip()
    raise SystemExit(f"В {sums_path} нет архива плагина {version}")


def check_all(root, version, sums=None):
    root = pathlib.Path(root)
    expected = json.loads((root / "tests/expected/scenarios.json").read_text(encoding="utf-8"))
    catalog = set(expected["scenarios"])
    platforms = expected["release"]["platforms"]
    digest = plugin_sha(sums, version) if sums else None
    reports = {}
    for p in sorted((root / "docs/regression").glob("*.md")):
        lines = p.read_text(encoding="utf-8-sig").splitlines()
        platform = header_platform(lines[0] if lines else "", version)
        if platform:
            reports.setdefault(platform.lower(), []).append(p)
    errors = []
    known = {name.lower() for name in platforms}
    for name in sorted(set(reports) - known):
        errors.append(f"платформа «{name}» не входит в release.platforms")
    for name, mode in platforms.items():
        found = reports.get(name.lower(), [])
        if not found:
            errors.append(f"нет отчёта регрессии {version} для {name}")
            continue
        required = required_runs(expected, version, mode)
        for p in found:
            text = p.read_text(encoding="utf-8-sig")
            errors += [f"{p.name}: {e}" for e in check_report(text, required, catalog)]
            m = SHA.search(text)
            if not m:
                errors.append(f"{p.name}: нет строки «Архив плагина: sha256 …»")
            elif digest and m.group(1) != digest:
                errors.append(f"{p.name}: прогон на другом архиве плагина (sha256 не совпадает со сборкой)")
        if mode == "full":
            raw = root / "docs/regression/raw" / version / name.lower()
            for sid, case in sorted(expected["scenarios"].items()):
                if case.get("critical"):
                    for n in range(1, required[sid] + 1):
                        if not (raw / f"{sid}-{n}.md").is_file():
                            errors.append(f"{name}: нет полного ответа {raw.relative_to(root)}/{sid}-{n}.md")
    return errors


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--version")
    ap.add_argument("--sums", help="dist/SHA256SUMS: сверить sha256 архива плагина в отчёте")
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root)
    version = args.version or json.loads((root / "plugin.json").read_text(encoding="utf-8"))["version"]
    errors = check_all(root, version, args.sums)
    for e in errors:
        print(e)
    if not errors:
        print(f"Регрессия {version}: релиз разрешён")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
