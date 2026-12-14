"""Проверка отчётов ручной регрессии перед релизом.

Единственный источник порогов и требований — tests/expected/scenarios.json:
  "release": {"runs": {"critical": 5, "focus": 3, "other": 1},
              "platforms": {"Codex": "full", "ChatGPT": "mandatory"}, "carry_star": false}
  у сценария: "critical": true | "focus": true (★) | "changed_in": "<версия>" (новый или изменённый)
              | "min_runs": N (не меньше N прогонов, например 10 для critical, уже проваливавшегося раньше).
Перенос: если в release есть "carry_over_from": "<прошлая версия>", строка `| ID | перенос <прошлая версия> |`
  засчитывается, только когда платформа в режиме full, сценарий не изменён после версии, где он реально прошёл (changed_in),
  и ни его серия (префикс), ни сам ID не указаны в release.rerun_series (правка раздела 1 или Gate — серии G и L прогоняются
  заново; отдельным ID автор записывает соседей по group изменённого правила вне этих серий),
  во всех отчётах той же платформы и той же модели (поле модели в заголовке совпадает дословно) за прошлую
  версию у него прошли все прогоны и их не меньше порога текущей версии, и в прошлых отчётах есть строка sha256. Полные ответы для
  перенесённых critical-сценариев берутся из docs/regression/raw/<версия, где сценарий реально прогонялся>/.
  Цепочка разрешается: строка «перенос 1.2.1» в отчёте 1.2.2 ведёт к результату в отчёте 1.2.1.

Отчёт — Markdown в docs/regression/ с первой строкой
  # Регрессия <версия> — <платформа>, <модель>, <дата>
строкой «Архив плагина: sha256 <64 hex>» и таблицей `| ID | прошло/всего | … |`.
Режим платформы full — все сценарии каталога по порогам; mandatory — обязательный набор (★ и сценарии с "file": true)
  по тем же порогам; critical — каждый critical-сценарий хотя бы один раз.
★ (critical или focus) не переносятся никогда (при любой правке навыка), если в release нет явного "carry_star": true;
  отсутствие ключа читается как запрет.
Для платформ в режиме full полные ответы critical-сценариев (при "raw_answers": "all" в release — всех
сценариев, прогнанных в этой версии) лежат в docs/regression/raw/<версия>/<платформа в нижнем регистре>/<ID>-<n>.md.

Использование: python scripts/check_regression_report.py --sums dist/SHA256SUMS [--root .] [--version X.Y.Z]
Код возврата 0 — релиз разрешён, 1 — нет; ошибки печатаются построчно.
"""
import argparse
import datetime
import json
import pathlib
import re
import sys

ROW = re.compile(r"^\|\s*(?:★\s*)?([GSNDLF]\d\d)\s*\|(.*)$")
ID_LIKE = re.compile(r"[GSNDLFГСНДЛФ]\s*\d\d")
HIDDEN_ROW = re.compile(r"\|\s*(?:★\s*)?[GSNDLFГСНДЛФ]\s*\d\d\s*\|")
PIPELESS = re.compile(r"^\s*(?:★\s*)?\**[GSNDLFГСНДЛФ]\s*\d\d\b.*\|")
RUNS = re.compile(r"\s*(\d+)/(\d+)\s*")
SHA = re.compile(r"^Архив плагина: sha256 ([0-9a-f]{64})\s*$")
MIN_RAW_CHARS = 20


def header_model(first_line):
    """Модель из заголовка отчёта (поле между платформой и датой)."""
    m = re.fullmatch(r"# Регрессия \S+ — [^,]+, (.+), \d{4}-\d{2}-\d{2}\s*", first_line)
    return m.group(1).strip() if m else None


def header_platform(first_line, version):
    """Платформа из первой строки «# Регрессия <версия> — <платформа>, <модель>, <ГГГГ-ММ-ДД>» или None."""
    m = re.fullmatch(rf"# Регрессия {re.escape(version)} — ([^,]+), (.+), (\d{{4}}-\d{{2}}-\d{{2}})\s*", first_line)
    if not m:
        return None
    try:
        datetime.date.fromisoformat(m.group(3))
    except ValueError:
        return None
    return m.group(1).strip()


def mentions_version(text, version):
    """Похоже ли на отчёт этой версии: «Регрессия» и номер версии в первой непустой строке."""
    line = next((l for l in text.splitlines() if l.strip()), "")
    return "Регрессия" in line and re.search(rf"(?<![\d.])v?{re.escape(version)}(?![\d.])", line) is not None


def visible_lines(text):
    """Строки с вырезанными HTML-комментариями и признаком «скрыта» (внутри ``` / ~~~ или комментария).

    Возвращает ([(номер, видимый текст, скрыта ли, исходная строка)], остался ли незакрытый блок).
    Строки делятся только по \n, как в Markdown.
    """
    fence = None
    comment = False
    out = []
    for n, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        if fence is not None:
            if re.fullmatch(rf"\s{{0,3}}{re.escape(fence[0])}{{{len(fence)},}}\s*", line):
                fence = None
            out.append((n, "", True, line))
            continue
        starts_hidden = comment
        visible, inside, rest = [], [], line
        while rest:
            if comment:
                end = rest.find("-->")
                if end < 0:
                    inside.append(rest)
                    rest = ""
                else:
                    inside.append(rest[:end])
                    comment, rest = False, rest[end + 3:]
            else:
                start = rest.find("<!--")
                if start < 0:
                    visible.append(rest)
                    rest = ""
                else:
                    visible.append(rest[:start])
                    comment, rest = True, rest[start + 4:]
        shown = "".join(visible)
        opener = None if starts_hidden else re.match(r"\s{0,3}(`{3,}|~{3,})", shown)
        if opener:
            fence = opener.group(1)
            out.append((n, "", True, line))
            continue
        hidden_row = HIDDEN_ROW.search(" ".join(inside))
        out.append((n, "" if hidden_row else shown, bool(hidden_row) or (starts_hidden and not shown.strip()), line))
    return out, fence is not None or comment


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
    if mode not in ("full", "mandatory"):
        raise ValueError(f"неизвестный режим платформы: {mode}")
    full = {sid: max(runs[tier(case, version)], case.get("min_runs", 0)) for sid, case in scenarios.items()}
    if mode == "mandatory":
        return {sid: n for sid, n in full.items() if is_star(scenarios[sid]) or scenarios[sid].get("file")}
    return full


def is_star(case):
    return bool(case.get("critical") or case.get("focus"))


def parse_rows(text):
    """Видимые строки сценариев с «прошло/всего»: {ID: (прошло, всего)}; ошибка формата или повтор — (0, 0); строки переноса — в carried_rows."""
    rows, seen = {}, {}
    lines, _ = visible_lines(text)
    for _, line, hidden, _ in lines:
        m = None if hidden else ROW.match(line)
        if not m:
            continue
        sid, cell = m.group(1), m.group(2).split("|")[0]
        seen[sid] = seen.get(sid, 0) + 1
        if re.fullmatch(r"\s*перенос \d+\.\d+\.\d+\s*", cell):
            continue
        r = RUNS.fullmatch(cell)
        rows[sid] = tuple(map(int, r.groups())) if r else (0, 0)
    for sid, count in seen.items():
        if count > 1:
            rows[sid] = (0, 0)
    return rows


def parse_carried(text, carry_from):
    """ID видимых строк с ячейкой «перенос <версия>»."""
    lines, _ = visible_lines(text)
    out = set()
    for _, line, hidden, _ in lines:
        m = None if hidden else ROW.match(line)
        if m and m.group(2).split("|")[0].strip() == f"перенос {carry_from}":
            out.add(m.group(1))
    return out


def check_report(text, required, catalog, carry=None, carry_from=None):
    """Ошибки отчёта; пустой список — отчёт проходит. carry — ID, которые можно перенести из carry_from."""
    carry = carry or set()
    errors, seen = [], {}
    lines, unclosed = visible_lines(text)
    if unclosed:
        errors.append("незакрытый блок кода или комментарий")
    for n, line, hidden, raw in lines:
        if hidden:
            cell = raw.strip().replace("<!--", "").strip().strip("|").split("|")[0]
            if HIDDEN_ROW.search(raw) or ("|" in raw and ID_LIKE.match(cell.strip())):
                errors.append(f"строка {n}: строка сценария внутри блока кода или комментария")
            continue
        if not line.lstrip().startswith("|"):
            if PIPELESS.match(line):
                errors.append(f"строка {n}: строка сценария без ведущей «|» — нужен формат «| ID | прошло/всего |»")
            continue
        first_cell = line.strip().strip("|").split("|")[0]
        m = ROW.match(line)
        if not m:
            if ID_LIKE.search(first_cell):
                errors.append(f"строка {n}: строка сценария не в формате «| ID | прошло/всего |»")
            continue
        sid, cells = m.group(1), m.group(2).split("|")
        if sid in seen:
            errors.append(f"{sid}: повтор строки (строки {seen[sid]} и {n})")
            continue
        seen[sid] = n
        if sid not in catalog:
            errors.append(f"{sid}: нет в каталоге сценариев")
            continue
        if carry_from and cells[0].strip() == f"перенос {carry_from}":
            if any(RUNS.fullmatch(c) for c in cells[1:]):
                errors.append(f"{sid}: в строке переноса не должно быть «прошло/всего»")
            if sid not in carry:
                errors.append(f"{sid}: перенос из {carry_from} не допускается (сценарий изменён или в {carry_from} не прошёл все прогоны по порогу)")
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


def read(path, errors):
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        errors.append(f"{path.name}: файл не в UTF-8")
        return None


def plugin_sha_line(text, errors, name):
    lines, _ = visible_lines(text)
    found = [SHA.match(line) for _, line, hidden, _ in lines if not hidden and line.startswith("Архив плагина:")]
    if len(found) != 1 or not found[0]:
        errors.append(f"{name}: нужна ровно одна строка «Архив плагина: sha256 <64 hex>» вне блоков кода")
        return None
    return found[0].group(1)


def version_key(v):
    return tuple(int(x) for x in re.findall(r"\d+", v))


def carried_rows(text):
    """{ID: версия} для видимых строк «| ID | перенос <версия> |»."""
    lines, _ = visible_lines(text)
    out = {}
    for _, line, hidden, _ in lines:
        m = None if hidden else ROW.match(line)
        if m:
            c = re.fullmatch(r"\s*перенос (\d+\.\d+\.\d+)\s*", m.group(2).split("|")[0])
            if c:
                out[m.group(1)] = c.group(1)
    return out


def resolve_source(sid, platform, model, version, need, history, depth=0):
    """Самая ранняя версия, в которой сценарий реально прошёл по порогу (по всем отчётам), с учётом цепочки переносов;
    None — перенос невозможен. Повтор строки сценария в отчёте — провал.

    Все отчёты платформы за версию должны быть той же модели, со строкой sha256 и с прошедшим результатом
    (свежим n/n или переносом из более ранней версии, который сам разрешается).
    """
    found = history.get((platform, version), [])
    if not found or depth > 10:
        return None
    sources = []
    for report_model, text in found:
        if report_model != model or not plugin_sha_line(text, [], ""):
            return None
        rows, carried = parse_rows(text), carried_rows(text)
        if sid in rows:
            passed, total = rows[sid]
            if total == 0 or passed != total or total < need:
                return None
            sources.append(version)
        elif sid in carried and version_key(carried[sid]) < version_key(version):
            src = resolve_source(sid, platform, model, carried[sid], need, history, depth + 1)
            if src is None:
                return None
            sources.append(src)
        else:
            return None
    return min(sources, key=version_key)


def check_all(root, version, sums):
    root = pathlib.Path(root)
    expected = json.loads((root / "tests/expected/scenarios.json").read_text(encoding="utf-8"))
    catalog = set(expected["scenarios"])
    platforms = expected["release"]["platforms"]
    carry_from = expected["release"].get("carry_over_from")
    rerun_series = set(expected["release"].get("rerun_series", []))
    no_star_carry = expected["release"].get("carry_star", False) is not True
    digest = plugin_sha(sums, version)
    errors, reports, texts, history = [], {}, {}, {}
    for p in sorted((root / "docs/regression").glob("*.md")):
        text = read(p, errors)
        if text is None:
            continue
        lines = text.splitlines()
        first = lines[0] if lines else ""
        any_version = re.match(r"# Регрессия (\d+\.\d+\.\d+) — ", first)
        if any_version and any_version.group(1) != version:
            old = header_platform(first, any_version.group(1))
            if old:
                history.setdefault((old, any_version.group(1)), []).append((header_model(first), text))
        platform = header_platform(first, version)
        if platform:
            reports.setdefault(platform, []).append(p)
            texts[p] = text
        elif mentions_version(text, version):
            errors.append(f"{p.name}: заголовок не в формате «# Регрессия {version} — <платформа>, <модель>, <ГГГГ-ММ-ДД>»")
    for name in sorted(set(reports) - set(platforms)):
        errors.append(f"платформа «{name}» не входит в release.platforms ({', '.join(platforms)})")
    for name, mode in platforms.items():
        found = reports.get(name, [])
        if not found:
            errors.append(f"нет отчёта регрессии {version} для {name}")
            continue
        required = required_runs(expected, version, mode)
        models = {header_model(texts[p].splitlines()[0]) for p in found}
        sources = {}
        if carry_from and mode == "full" and len(models) == 1:
            model = next(iter(models))
            for sid, need in required.items():
                changed = expected["scenarios"][sid].get("changed_in")
                if changed == version or sid[0] in rerun_series or sid in rerun_series or (no_star_carry and is_star(expected["scenarios"][sid])):
                    continue
                src = resolve_source(sid, name, model, carry_from, need, history)
                if src and not (changed and version_key(changed) > version_key(src)):
                    sources[sid] = src
        carry = set(sources)
        carried = None
        for p in found:
            text = texts[p]
            mine = set(parse_carried(text, carry_from)) if carry_from else set()
            carried = mine if carried is None else carried & mine
            errors += [f"{p.name}: {e}" for e in check_report(text, required, catalog, carry, carry_from)]
            sha = plugin_sha_line(text, errors, p.name)
            if sha and sha != digest:
                errors.append(f"{p.name}: прогон на другом архиве плагина (sha256 не совпадает со сборкой)")
        if mode == "full":
            raw_all = expected["release"].get("raw_answers") == "all"
            for sid, case in sorted(expected["scenarios"].items()):
                is_carried = sid in (carried or set()) and sid in sources
                # Перенесённые сценарии прогонялись по правилам своей версии: там обязательны были только critical.
                if case.get("critical") or (raw_all and not is_carried and sid in required):
                    src = sources[sid] if is_carried else version
                    raw = root / "docs/regression/raw" / src / name.lower()
                    for n in range(1, required[sid] + 1):
                        f = raw / f"{sid}-{n}.md"
                        if not f.is_file():
                            errors.append(f"{name}: нет полного ответа {f.relative_to(root).as_posix()}")
                        elif len("".join(f.read_text(encoding="utf-8-sig", errors="replace").split())) < MIN_RAW_CHARS:
                            errors.append(f"{name}: пустой полный ответ {f.relative_to(root).as_posix()}")
    return errors


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--version")
    ap.add_argument("--sums", required=True, help="dist/SHA256SUMS собранной версии: sha256 архива плагина в отчёте сверяется с ним")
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
