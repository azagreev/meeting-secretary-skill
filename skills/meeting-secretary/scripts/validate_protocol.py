"""Validate the fixed Markdown structure of a meeting protocol."""
import argparse
from pathlib import Path
import re
import sys


def _load_markdown_tools():
    # Resolve the bundled package for both the CLI and file-based imports.
    scripts = str(Path(__file__).resolve().parent)
    sys.path.insert(0, scripts)
    try:
        from _meeting_secretary_vendor.markdown_it import MarkdownIt
        from _meeting_secretary_vendor.markdown_it.rules_block.table import escapedSplit
    finally:
        sys.path.remove(scripts)
    parser = MarkdownIt("commonmark").enable("table")
    return parser, escapedSplit


MARKDOWN_PARSER, _split_table_cells = _load_markdown_tools()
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
PLAIN_INLINE_HTML = re.compile(
    r"<br[ \t]*/?>|</?(?:b|code|del|em|i|mark|s|small|span|strong|sub|sup|u)[ \t]*>",
    re.IGNORECASE | re.ASCII,
)


def valid_task_row(row):
    cells = _split_table_cells(row.rstrip(" \t"))
    # Leading and trailing pipes yield empty entries alongside the four cells.
    return len(cells) == 6 and cells[0] == cells[-1] == ""


def valid_task_table(lines, start, end, table_spans):
    nonblank = [i for i in range(start, end) if lines[i].strip(" \t")]
    if not nonblank:
        return False
    first, last = nonblank[0], nonblank[-1] + 1
    rows = lines[first:last]
    if rows in (["Не зафиксировано"], ["Не зафиксировано."]):
        return True
    if (first, last) not in table_spans or len(rows) < 3 or rows[0] != TASK_HEADER:
        return False
    if not re.fullmatch(r"\|(?:[ \t]*:?-+:?[ \t]*\|){4}", rows[1]):
        return False
    # GFM parsers can fill or truncate rows, so validate their original delimiters.
    return all(valid_task_row(row) for row in rows[2:])


def outline(lines, tokens):
    headings = []
    errors = []
    max_nesting = MARKDOWN_PARSER.options.maxNesting
    for token in tokens:
        if token.type == "heading_open":
            index = token.map[0]
            headings.append((index, lines[index]))
        elif token.type == "html_block" or any(
            child.type == "html_inline" and not PLAIN_INLINE_HTML.fullmatch(child.content)
            for child in token.children or ()
        ):
            errors.append("HTML-разметка может скрыть структуру Markdown")
        elif token.type == "fence":
            start, end = token.map
            # The parser preserves a newline per content line and excludes fence markers.
            if end - start != token.content.count("\n") + 2:
                errors.append("блок кода не закрыт")
        elif (
            token.type in {"blockquote_open", "list_item_open"}
            and token.level + 1 >= max_nesting
        ):
            errors.append("превышена допустимая вложенность Markdown, разделы могут быть скрыты")
    return headings, errors


def format_errors(markdown, mode, require_self_check=False):
    # CommonMark recognizes only CR, LF and CRLF as line endings.
    normalized = markdown.replace("\r\n", "\n").replace("\r", "\n")
    mode_line, _, body = normalized.partition("\n")
    if mode_line != f"Режим: {mode}":
        yield f"первая строка должна быть «Режим: {mode}»"

    # Keep token line maps and fence content line counts comparable at EOF.
    if not body.endswith("\n"):
        body += "\n"
    lines = body.split("\n")
    tokens = MARKDOWN_PARSER.parse(body)
    nonblank = [index for index, line in enumerate(lines) if line.strip(" \t")]
    status_lines = {index for index, line in enumerate(lines) if line.strip() == FINISH}
    for token in tokens:
        if token.type in {"fence", "code_block"}:
            status_lines.difference_update(range(*token.map))
    status = sorted(status_lines)
    content_end = len(lines)
    if status:
        last = status[-1]
        if status != nonblank[-1:] or lines[last] != FINISH:
            yield "самопроверка отмечается один раз и только в конце протокола"
        elif last == 0 or lines[last - 1].strip(" \t") or not any(
            token.type == "paragraph_open" and token.level == 0 and token.map == [last, last + 1]
            for token in tokens
        ):
            yield "самопроверка должна быть отдельным абзацем после пустой строки"
        if last == nonblank[-1]:
            content_end = last
    elif require_self_check:
        yield "самопроверка не указана в последней строке"

    headings, syntax_errors = outline(lines, tokens)
    yield from syntax_errors
    if tuple(line for _, line in headings) != HEADINGS[mode] or any(
        line.strip(" \t") for line in lines[:headings[0][0]]
    ):
        yield "разделы должны совпадать с заголовками режима и идти в порядке шаблона"
        return

    if mode in ("OPERATIONS", "HYBRID"):
        start = headings[2][0] + 1
        end = headings[3][0] if mode == "HYBRID" else content_end
        table_spans = {tuple(token.map) for token in tokens if token.type == "table_open" and token.level == 0}
        if not valid_task_table(lines, start, end, table_spans):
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
