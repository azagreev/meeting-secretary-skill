#!/usr/bin/env python3
"""Механическая проверка структуры первого ответа шага 1 в полных ответах регрессии.

Читает файлы docs/regression/raw/<версия>/<платформа>/<ID>-<n>.md (формат: «## Ход N», внутри
«### Пользователь» и «### Codex» или «### ChatGPT»). Берёт первый ответ модели и проверяет:
- пять заголовков шаблона шага 1 по порядку: Шапка встречи, Карта спикеров, Очищенный транскрипт,
  Вырезано, Вопросы (уровень заголовка любой);
- последняя непустая строка — точная фраза гейта (если это промежуточная «Часть N» — не требуется;
  если фраза отличается только конечной точкой — наблюдение, не нарушение).
Ответ, который начинается строкой «Режим: OPERATIONS|WIKI|HYBRID», — протокол без подтверждения
очистки, а не шаг 1: такие ответы пропускаются.

Использование: python scripts/check_step1_structure.py <файл или папка> [...]
Коды выхода: 0 — нарушений нет, 1 — есть нарушения, 2 — не найдено ни одного ответа.
"""
import pathlib
import re
import sys

HEADINGS = ["Шапка встречи", "Карта спикеров", "Очищенный транскрипт", "Вырезано", "Вопросы"]
GATE = "Подтверди карту спикеров и правки (или укажи исправления) — после твоего „ок“ соберу протокол."
PROTOCOL_FIRST = re.compile(r"^Режим: (OPERATIONS|WIKI|HYBRID)\s*$")
TURN = re.compile(r"^## Ход \d+\s*$", re.M)
ASSISTANT = re.compile(r"^### (Codex|ChatGPT)\s*$", re.M)
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
PART = re.compile(r"\bЧасть \d+", re.I)


def first_answer(text):
    """Текст первого ответа модели или None."""
    parts = TURN.split(text)
    if len(parts) < 2:
        return None
    m = ASSISTANT.search(parts[1])
    return parts[1][m.end():].strip("\n") if m else None


def plain(line):
    """Строка без Markdown-выделения по краям."""
    return line.strip().strip("*_").strip()


def check_answer(answer):
    """Список (вид, описание): вид 'error' или 'note'. Пустой список — ответ в порядке; None — не шаг 1."""
    lines = [l for l in answer.splitlines() if l.strip()]
    if not lines:
        return [("error", "пустой ответ")]
    if any(PROTOCOL_FIRST.match(plain(l)) for l in lines[:3]):
        return None
    found = []
    for l in lines:
        m = HEADING.match(l.strip())
        if m:
            title = plain(m.group(1))
            if title in HEADINGS:
                found.append(title)
    issues = []
    missing = [h for h in HEADINGS if h not in found]
    if missing:
        issues.append(("error", "нет разделов: " + ", ".join(missing)))
    else:
        order = [found.index(h) for h in HEADINGS]
        if order != sorted(order):
            issues.append(("error", "разделы не по порядку шаблона"))
    last = plain(lines[-1])
    if last != GATE:
        if last.rstrip(".") == GATE.rstrip("."):
            issues.append(("note", "фраза гейта отличается только конечной точкой"))
        elif any(PART.search(l) for l in lines if HEADING.match(l.strip()) or l.lstrip().startswith("**")):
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
