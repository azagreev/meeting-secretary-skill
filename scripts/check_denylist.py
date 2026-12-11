#!/usr/bin/env python3
"""Ищет запрещённые строки (реальные имена, названия компаний) в репозитории.

Список запретов берётся из переменной окружения MS_DENYLIST: одна строка на запрет,
пустые строки и строки с # пропускаются. Сравнение без учёта регистра, по подстроке,
поэтому достаточно указать основу слова («Дастан» ловит и «Дастану»).

Проверяются все версии всех файлов, достижимые из HEAD (вся история ветки), а также
содержимое zip-архивов любой вложенности (docx тоже zip).
Двоичные файлы без zip (картинки, pdf) не проверяются: в них нельзя искать текст. В журнал CI сами запреты
не печатаются: только номер запрета и место. Если запрет попал в путь файла,
путь тоже скрывается.

Коды выхода: 0 — чисто или список не задан, 1 — найдены совпадения,
2 — список не задан, а запуск с --require (так проверка идёт перед релизом).
"""
import io
import os
import subprocess
import sys
from zipfile import BadZipFile, ZipFile

ENV = "MS_DENYLIST"
MAX_DEPTH = 5


def load_terms(raw):
    terms = []
    for line in raw.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            terms.append(line.casefold())
    return terms


def matches(text, terms):
    folded = text.casefold()
    return [i + 1 for i, t in enumerate(terms) if t in folded]


def scan_bytes(data, terms, depth=0):
    """Возвращает список (вложенный путь или '', номера запретов).

    Архив проверяется по именам и содержимому файлов внутри; если это не архив
    или он не открывается, проверяется сам текст.
    """
    if depth < MAX_DEPTH and data[:2] == b"PK":
        try:
            hits = []
            with ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    name_hits = matches(info.filename, terms)
                    if name_hits:
                        hits.append(("<имя внутри архива скрыто>", name_hits))
                    for inner, nums in scan_bytes(z.read(info), terms, depth + 1):
                        label = "<скрыто>" if name_hits else info.filename
                        hits.append((f"{label}/{inner}" if inner else label, nums))
            return hits
        except (BadZipFile, OSError, RuntimeError, ValueError, NotImplementedError):
            pass
    if b"\0" in data[:8192]:
        # Двоичный файл (картинка, pdf): в случайных байтах короткие запреты находятся ложно.
        return []
    found = matches(data.decode("utf-8", errors="ignore"), terms)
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


def scan_repo(root, terms, rev="HEAD"):
    report = []
    for sha, path in reachable_blobs(root, rev):
        data = git("cat-file", "blob", sha, cwd=root)
        path_hits = matches(path, terms)
        shown = f"<путь скрыт, blob {sha[:12]}>" if path_hits else f"{path} (blob {sha[:12]})"
        if path_hits:
            report.append((shown, "", path_hits))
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
        print(f"::error::Найден запрет № {', '.join(map(str, nums))}: {where}")
    print("Найденное нужно убрать не только из текущих файлов, но и из истории ветки до слияния.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
