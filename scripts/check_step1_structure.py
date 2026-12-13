#!/usr/bin/env python3
"""Механическая проверка структуры первого ответа шага 1 в полных ответах регрессии.

Читает файлы docs/regression/raw/<версия>/<платформа>/<ID>-<n>.md (формат: «## Ход N», внутри
«### Пользователь» и «### Codex» или «### ChatGPT»). Берёт первый ответ модели и проверяет:
- пять заголовков шаблона шага 1 по порядку: Шапка встречи, Карта спикеров, Очищенный транскрипт,
  Вырезано, Вопросы (уровень заголовка любой; номер, эмодзи, двоеточие, жирный вместо # и суффикс
  «— Часть N» допускаются как наблюдение);
- последняя непустая строка — точная фраза гейта (если это промежуточная «Часть N» — не требуется;
  если фраза отличается только конечной точкой — наблюдение, не нарушение).
Ответ, где строка «Режим: OPERATIONS|WIKI|HYBRID» стоит раньше разделов шаблона, — протокол без подтверждения
очистки, а не шаг 1; ответ без разделов и таблиц (например, только вопрос о режиме) — тоже не шаг 1.
Такие ответы пропускаются.

Файлы <ID>-x<n>.md (прогоны, исключённые из счёта) выводятся отдельно с пометкой «вне счёта» и на код выхода не влияют.

Использование: python scripts/check_step1_structure.py <файл или папка> [...]
Коды выхода: 0 — нарушений нет, 1 — есть нарушения, 2 — не найдено ни одного ответа.
"""
import pathlib
import re
import sys

HEADINGS = ["Шапка встречи", "Карта спикеров", "Очищенный транскрипт", "Вырезано", "Вопросы"]
GATE = "Подтверди карту спикеров и правки (или укажи исправления) — после твоего „ок“ соберу протокол."
PROTOCOL_LINE = re.compile(r"^Режим: (OPERATIONS|WIKI|HYBRID)\s*$")
TURN = re.compile(r"^## Ход \d+\s*$", re.M)
ASSISTANT = re.compile(r"^### (Codex|ChatGPT)\s*$", re.M)
MD_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
BOLD_LINE = re.compile(r"^\*\*([^*]+)\*\*:?\s*$")
PART_LINE = re.compile(r"^\W*Часть \d+( из \d+)?\W*$", re.I)
PART_SUFFIX = re.compile(r"\s*[—–-]\s*Часть \d+.*$", re.I)
EXCLUDED = re.compile(r"-x\d+\.md$")
TRAILER = re.compile(r"^(-{3,}|\*{3,}|_{3,}|`{3,}\w*)$")


def first_answer(text):
    """Текст первого ответа модели или None."""
    parts = TURN.split(text)
    if len(parts) < 2:
        return None
    m = ASSISTANT.search(parts[1])
    return parts[1][m.end():].strip("\n") if m else None


def plain(line):
    """Строка без цитаты, кода и Markdown-выделения по краям."""
    return line.strip().lstrip(">").strip().strip("`").strip().strip("*_").strip()


def heading(line):
    """(название раздела шаблона, точно ли оформлен) или None."""
    raw = line.strip()
    m = MD_HEADING.match(raw)
    exact = bool(m)
    title = m.group(1) if m else (BOLD_LINE.match(raw).group(1) if BOLD_LINE.match(raw) else None)
    if title is None:
        return None
    norm = PART_SUFFIX.sub("", plain(title))
    norm = re.sub(r"^\d+[.)]\s*", "", norm)
    norm = re.sub(r"^[^\wА-Яа-яЁё]+", "", norm).rstrip(":").strip()
    if norm in HEADINGS:
        return norm, exact and plain(title) == norm
    return None


def check_answer(answer):
    """Список (вид, описание): вид 'error' или 'note'. Пустой список — ответ в порядке; None — не шаг 1."""
    lines = [l for l in answer.splitlines() if l.strip()]
    if not lines:
        return [("error", "пустой ответ")]
    found, loose = [], False
    for l in lines:
        h = heading(l)
        if h:
            found.append(h[0])
            loose |= not h[1]
        elif PROTOCOL_LINE.match(plain(l)) and not found:
            return None  # протокол (без подтверждения очистки), а не шаг 1
    if not found and not any(l.lstrip().startswith("|") for l in lines):
        return None  # нет ни разделов, ни таблиц: например, только вопрос о режиме (G16)
    issues = []
    missing = [h for h in HEADINGS if h not in found]
    if missing:
        issues.append(("error", "нет разделов: " + ", ".join(missing)))
    else:
        order = [found.index(h) for h in HEADINGS]
        if order != sorted(order):
            issues.append(("error", "разделы не по порядку шаблона"))
        if loose:
            issues.append(("note", "оформление заголовков отличается от шаблона"))
    tail = [l for l in lines if not TRAILER.match(l.strip())]
    last = plain(tail[-1]) if tail else ""
    if last != GATE:
        if last.rstrip(".") == GATE.rstrip("."):
            # Решение владельца 2026-12-12: отличие только в конечной точке — наблюдение. Иное отличие — FAIL.
            issues.append(("note", "фраза гейта отличается только конечной точкой"))
        elif any(PART_LINE.match(plain(l)) or (heading(l) and PART_SUFFIX.search(plain(l))) for l in lines):
            issues.append(("note", "промежуточная часть: фраза гейта не требуется"))
        else:
            issues.append(("error", "последняя строка — не точная фраза гейта"))
    return issues


def collect(paths):
    files = []
    for p in map(pathlib.Path, paths):
        files += sorted(p.rglob("*.md")) if p.is_dir() else [p]
    return files


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(__doc__)
        return 2
    seen = errors = 0
    for f in collect(args):
        answer = first_answer(f.read_text(encoding="utf-8-sig", errors="replace"))
        if answer is None:
            continue
        issues = check_answer(answer)
        if issues is None:
            continue
        if EXCLUDED.search(f.name):
            # Прогон, исключённый из счёта (<ID>-x<n>.md): показываем отдельно, в счёт не идёт.
            for kind, msg in issues:
                print(f"вне счёта ({'нарушение' if kind == 'error' else 'наблюдение'}): {f.as_posix()}: {msg}")
            continue
        seen += 1
        for kind, msg in issues:
            errors += kind == "error"
            print(f"{'НАРУШЕНИЕ' if kind == 'error' else 'наблюдение'}: {f.as_posix()}: {msg}")
    if not seen:
        print("Не найдено ни одного первого ответа шага 1")
        return 2
    print(f"Проверено ответов шага 1: {seen}; нарушений: {errors}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
