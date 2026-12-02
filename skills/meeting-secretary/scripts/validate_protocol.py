"""Validate the fixed Markdown structure of a meeting protocol."""
import argparse
from pathlib import Path
import re
import sys


OPERATIONS = (
    "## 1. Цель / контекст",
    "## 2. Решения / договорённости",
    "## 3. Задачи",
)
HEADINGS = {
    "OPERATIONS": OPERATIONS,
    "WIKI": (
        "## 1. Executive Summary",
        "## 2. Общая картина",
        "## 3. Правила и нюансы",
        "## 4. Термины",
        "## 5. Открытые вопросы для Wiki",
    ),
    "HYBRID": OPERATIONS + ("## 4. Общая картина", "## 5. Правила и нюансы"),
}
TASK_HEADER = "| Задача | Тип (обычная / снятие неопределённости) | Owner | Срок |"
FINISH = "Протокол готов. Самопроверка пройдена."
ATX_HEADING = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
CELL_SEPARATOR = re.compile(r"(?<!\\)(?:\\\\)*\|")
HTML_BLOCK = re.compile(r"^ {0,3}<(?:[!/?]|[A-Za-z][\w:-]*(?:[ \t>/]|$))")
NESTED_HEADING = re.compile(
    r"^[ \t]*(?:>[ \t]*|(?:[-+*]|\d+[.)])[ \t]+)+#{1,6}(?:\s|$)"
)


def valid_task_table(lines):
    nonblank = [i for i, line in enumerate(lines) if line.strip()]
    if not nonblank:
        return False
    lines = lines[nonblank[0]:nonblank[-1] + 1]
    if lines in (["Не зафиксировано"], ["Не зафиксировано."]):
        return True
    if len(lines) < 3 or lines[0] != TASK_HEADER:
        return False
    if not re.fullmatch(r"\|(?:\s*:?-+:?\s*\|){4}", lines[1]):
        return False
    # A literal pipe in a Markdown table cell must be escaped.
    return all(
        row.startswith("|") and row.rstrip().endswith("|")
        and len(CELL_SEPARATOR.findall(row)) == 5
        for row in lines[2:]
    )


def outline(lines):
    headings = []
    errors = []
    fence = ""
    paragraph = False
    for index, line in enumerate(lines):
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if marker:
            fence = marker[1]
            paragraph = False
            continue
        if HTML_BLOCK.match(line):
            errors.append("HTML-блок может скрыть структуру Markdown")
        if ATX_HEADING.match(line) or NESTED_HEADING.match(line) or (
            paragraph and SETEXT_UNDERLINE.fullmatch(line)
        ):
            headings.append((index, line))
            paragraph = False
            continue
        paragraph = bool(re.match(r"^ {0,3}\S", line)) and not bool(
            re.match(r"^ {0,3}(?:[|>]|[-+*]\s|\d+[.)]\s)", line)
        )
    if fence:
        errors.append("блок кода не закрыт")
    return headings, errors


def format_errors(markdown, mode, require_self_check=False):
    lines = markdown.splitlines()
    if not lines or lines[0] != f"Режим: {mode}":
        yield f"первая строка должна быть «Режим: {mode}»"

    lines = lines[1:]
    nonblank = [index for index, line in enumerate(lines) if line.strip()]
    status = [index for index, line in enumerate(lines) if line.strip() == FINISH]
    if status:
        if status != nonblank[-1:] or lines[status[0]] != FINISH:
            yield "самопроверка отмечается один раз и только в конце протокола"
        elif status[0] == 0 or lines[status[0] - 1].strip():
            yield "самопроверка должна быть отдельным абзацем после пустой строки"
        if lines[nonblank[-1]] == FINISH:
            lines = lines[:nonblank[-1]]
    elif require_self_check:
        yield "самопроверка не указана в последней строке"

    headings, syntax_errors = outline(lines)
    yield from syntax_errors
    if tuple(line for _, line in headings) != HEADINGS[mode] or any(
        line.strip() for line in lines[:headings[0][0]]
    ):
        yield "разделы должны совпадать с заголовками режима и идти в порядке шаблона"
        return

    if mode in ("OPERATIONS", "HYBRID"):
        start = headings[2][0] + 1
        end = headings[3][0] if mode == "HYBRID" else len(lines)
        if not valid_task_table(lines[start:end]):
            yield "таблица задач должна содержать точный заголовок и четыре ячейки в каждой строке"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=HEADINGS, required=True)
    parser.add_argument("--require-self-check", action="store_true")
    parser.add_argument("markdown", type=Path)
    args = parser.parse_args()
    try:
        markdown = args.markdown.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        parser.error(str(error))
    errors = list(format_errors(markdown, args.mode, args.require_self_check))
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
