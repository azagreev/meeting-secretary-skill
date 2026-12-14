#!/usr/bin/env python3
"""Ищет запрещённые строки (реальные имена, названия компаний) в репозитории.

Список запретов берётся из переменной окружения MS_DENYLIST: одна строка на запрет,
пустые строки и строки с # пропускаются. Сравнение без учёта регистра, по подстроке,
поэтому достаточно указать основу слова («Дастан» ловит и «Дастану»).

Проверяются все версии всех файлов, достижимые из HEAD (вся история ветки), все пути в этой
истории, авторы и сообщения коммитов, а также содержимое zip-архивов любой вложенности
(docx тоже zip). Регистр, ё/е и форма Unicode (NFC/NFD) не важны; UTF-16 читается как текст.
Нечитаемая запись архива (шифрование, повреждение) — тоже ошибка: её нельзя проверить.
Двоичные файлы без zip (картинки, pdf) не проверяются: в них нельзя искать текст. В журнал CI сами запреты
не печатаются: только номер запрета и место. Если запрет попал в путь файла,
путь тоже скрывается.

Коды выхода: 0 — чисто или список не задан, 1 — найдены совпадения,
2 — список не задан, а запуск с --require (так проверка идёт перед релизом).
"""
import io
import unicodedata
import zlib
import os
import subprocess
import sys
from zipfile import BadZipFile, ZipFile

ENV = "MS_DENYLIST"
MAX_DEPTH = 5


def fold(text):
    """Регистр, составные символы (NFD из macOS) и ё/е не должны мешать совпадению."""
    return unicodedata.normalize("NFC", text).casefold().replace("ё", "е")


def load_terms(raw):
    terms = []
    for line in raw.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            terms.append(fold(line))
    return terms


def matches(text, terms):
    folded = fold(text)
    return [i + 1 for i, t in enumerate(terms) if t in folded]


def entry_name(info):
    """Имя внутри zip: без флага UTF-8 Windows-архиваторы пишут cp866, а zipfile читает его как cp437."""
    if info.flag_bits & 0x800:
        return info.filename
    raw = info.filename.encode("cp437", errors="replace")
    for enc in ("utf-8", "cp866"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return info.filename


def decode_text(data):
    """Текст или None для двоичного файла. UTF-16 (выгрузки Windows и Teams) читается как текст."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="ignore")
    head = data[:8192]
    if b"\0" in head:
        if len(head) >= 4 and head[1::2].count(0) > len(head) // 4:
            return data.decode("utf-16-le", errors="ignore")
        if len(head) >= 4 and head[0::2].count(0) > len(head) // 4:
            return data.decode("utf-16-be", errors="ignore")
        # Двоичный файл (картинка, pdf): в случайных байтах короткие запреты находятся ложно.
        return None
    return data.decode("utf-8", errors="ignore")


UNREADABLE = 0  # номер «запрета» для записи, которую не удалось прочитать


def scan_bytes(data, terms, depth=0):
    """Возвращает список (вложенный путь или '', номера запретов).

    Архив проверяется по именам и содержимому файлов внутри; если это не архив
    или он не открывается, проверяется сам текст. Запись архива, которую нельзя
    прочитать (шифрование, повреждение), возвращается с номером 0: проверить её нельзя.
    """
    if depth < MAX_DEPTH and data[:2] == b"PK":
        try:
            z = ZipFile(io.BytesIO(data))
            infos = z.infolist()
        except (BadZipFile, OSError, RuntimeError, ValueError, NotImplementedError):
            z = None
        if z is not None:
            hits = []
            with z:
                for info in infos:
                    if info.is_dir():
                        continue
                    name = entry_name(info)
                    name_hits = matches(name, terms)
                    label = "<скрыто>" if name_hits else name
                    if name_hits:
                        hits.append(("<имя внутри архива скрыто>", name_hits))
                    try:
                        inner_data = z.read(info)
                    except (BadZipFile, OSError, RuntimeError, ValueError, NotImplementedError, zlib.error, EOFError):
                        hits.append((label, [UNREADABLE]))
                        continue
                    for inner, nums in scan_bytes(inner_data, terms, depth + 1):
                        hits.append((f"{label}/{inner}" if inner else label, nums))
            return hits
    text = decode_text(data)
    if text is None:
        return []
    found = matches(text, terms)
    return [("", found)] if found else []


def git(*args, cwd, data=None):
    return subprocess.run(["git", *args], cwd=cwd, input=data, capture_output=True, check=True).stdout


def reachable_blobs(root, rev="HEAD"):
    """(sha, путь) каждой версии каждого файла, достижимой из rev; один sha — один раз."""
    seen = {}
    for line in git("rev-list", "--objects", rev, cwd=root).decode("utf-8", "replace").splitlines():
        sha, _, path = line.partition(" ")
        if path and sha not in seen:
            seen[sha] = path
    if not seen:
        return []
    types = git("cat-file", "--batch-check=%(objectname) %(objecttype)", cwd=root,
                data="\n".join(seen).encode()).decode().split("\n")
    return [(s, seen[s]) for s, _, kind in (t.partition(" ") for t in types if t) if kind == "blob"]


def history_paths(root, rev="HEAD"):
    """Все пути, которые когда-либо были в истории rev (один blob может лежать под разными именами)."""
    out = git("log", "--format=", "--name-only", "--no-renames", "-z", rev, cwd=root)
    return sorted({p for p in out.decode("utf-8", "replace").split("\0") if p.strip()})


def commit_texts(root, rev="HEAD"):
    """(sha, авторы и сообщение) каждого коммита истории rev."""
    out = git("log", "-z", "--format=%H%n%an%n%ae%n%cn%n%ce%n%B", rev, cwd=root).decode("utf-8", "replace")
    for record in out.split("\0"):
        if record.strip():
            sha, _, rest = record.strip("\n").partition("\n")
            yield sha, rest


def scan_repo(root, terms, rev="HEAD"):
    report = []
    for path in history_paths(root, rev):
        nums = matches(path, terms)
        if nums:
            report.append(("<путь скрыт>", "", nums))
    for sha, text in commit_texts(root, rev):
        nums = matches(text, terms)
        if nums:
            report.append((f"коммит {sha[:12]}: автор или сообщение", "", nums))
    for sha, path in reachable_blobs(root, rev):
        data = git("cat-file", "blob", sha, cwd=root)
        shown = f"<путь скрыт, blob {sha[:12]}>" if matches(path, terms) else f"{path} (blob {sha[:12]})"
        for inner, nums in scan_bytes(data, terms):
            report.append((shown, inner, nums))
    return report


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    require = "--require" in args
    args = [a for a in args if a != "--require"]
    root = args[0] if args else "."
    terms = load_terms(os.environ.get(ENV, ""))
    if not terms and require:
        print(f"::error::Список запретов {ENV} не задан; без него релиз не выпускается")
        return 2
    if not terms:
        print(f"::warning::Список запретов {ENV} не задан (секрет не заведён или недоступен в этом запуске); проверка пропущена")
        return 0
    report = scan_repo(root, terms)
    if not report:
        print(f"Запрещённых строк нет (запретов в списке: {len(terms)})")
        return 0
    for shown, inner, nums in report:
        where = f"{shown} → {inner}" if inner else shown
        if nums == [UNREADABLE]:
            print(f"::error::Запись архива не читается (шифрование или повреждение), проверить нельзя: {where}")
        else:
            print(f"::error::Найден запрет № {', '.join(map(str, nums))}: {where}")
    print("Найденное нужно убрать не только из текущих файлов, но и из истории ветки до слияния.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
