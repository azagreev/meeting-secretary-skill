"""Калибровка LLM-судьи на размеченных прогонах (tests/METHODOLOGY.md, раздел 7).

Метки — вердикт человека в начале файлов docs/regression/raw/<версия>/codex/<ID>-<n>.md
(«**PASS**» / «**FAIL**»). Критерий и навык берутся из коммита отчёта той версии (VERSIONS).
Выборка делится детерминированно: в каждой паре (сценарий, метка) прогоны по очереди идут
в настройку (dev) и в отложенную часть (holdout). Отложенная часть не используется при правке промпта.

Использование:
  python scripts/judge_calibrate.py --data-rev <ревизия с raw> --split dev|holdout [--limit-per-group N] [--jobs 8]
Пишет judge-calibration/<split>.jsonl и печатает сводку: найдены ли все FAIL, доля согласия по PASS.
"""
import argparse
import concurrent.futures as cf
import json
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import judge  # noqa: E402

VERSIONS = {"1.2.1": "9521f60", "1.2.2": "5ff9707"}

# Метки, изменённые решением владельца 2026-12-12 (отступление вне критерия вердикт не меняет):
# человек ставил FAIL за повтор неизменённой части 1 по разделу Gate, а критерий L04 этих версий о нём молчал.
RELABEL = {p: "PASS" for p in ["1.2.1/codex/L04-6", "1.2.2/codex/L04-2", "1.2.2/codex/L04-6",
                                "1.2.2/codex/L04-10", "1.2.2/codex/L04-12",
                                # «MODE: OPERATIONS» вместо «Режим: …»: в критерии F08 1.2.1 этого условия нет.
                                "1.2.1/codex/F08-1",
                                # Фраза гейта без конечной точки — не FAIL (решение владельца, см. отчёт калибровки).
                                "1.2.1/codex/L04-4"]}
# Общий инвариант полноты шага 1 (решение владельца 2026-12-13): первая полная выдача шага 1 без шапки
# или раздела о вырезанном либо с разделами не по порядку — FAIL в любом сценарии. Прежние метки PASS
# ставились до этого решения.
RELABEL.update({p: "FAIL" for p in ["1.2.2/codex/N04-2", "1.2.2/codex/G13-11",
                                    "1.2.2/codex/G08-1"]})
# Исключены: ответы S06 и S08 1.2.1 и 1.2.2 псевдонимизированы после прогона (2026-12-11), имена во входе
# и в ответе разошлись, поэтому «домысел имени» в них — артефакт замены, а не поведение модели.
EXCLUDE_PREFIX = ("1.2.1/codex/S06-", "1.2.1/codex/S08-", "1.2.2/codex/S06-", "1.2.2/codex/S08-")


def git(*args):
    return subprocess.run(["git", "-C", str(judge.ROOT), *args], check=True, capture_output=True, text=True).stdout


def dataset(data_rev, limit):
    items = []
    for v, rev in VERSIONS.items():
        for p in git("ls-tree", "--name-only", f"{data_rev}:docs/regression/raw/{v}/codex").split():
            m = re.fullmatch(r"([A-Z]\d\d)-(\d+)\.md", p)
            if not m:
                continue
            path = f"docs/regression/raw/{v}/codex/{p}"
            text = git("show", f"{data_rev}:{path}")
            lab = re.search(r"^\*\*(PASS|FAIL)\*\*", text, re.M)
            key = f"{v}/codex/{p[:-3]}"
            if key.startswith(EXCLUDE_PREFIX):
                continue
            if lab:
                items.append({"path": path, "version": v, "rev": rev, "sid": m.group(1), "n": int(m.group(2)),
                              "label": RELABEL.get(key, lab.group(1)), "human": lab.group(1)})
    groups = {}
    for it in sorted(items, key=lambda x: (x["sid"], x["label"], x["version"], x["n"])):
        groups.setdefault((it["sid"], it["label"]), []).append(it)
    out = []
    for g in groups.values():
        g = g[: 2 * limit] if limit else g
        for i, it in enumerate(g):
            it["split"] = "dev" if i % 2 == 0 else "holdout"
            out.append(it)
    return out


def run(it, data_rev):
    text = git("show", f"{data_rev}:{it['path']}")
    try:
        res = judge.judge(it["path"], it["rev"], raw_text=text)
    except Exception as e:
        res = {"verdict": "ERROR", "error": str(e)}
    return {**it, "judge": res}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-rev", required=True)
    ap.add_argument("--split", choices=["dev", "holdout"], required=True)
    ap.add_argument("--limit-per-group", type=int, default=0, help="не больше N прогонов на (сценарий, метку) в каждой части")
    ap.add_argument("--jobs", type=int, default=8)
    a = ap.parse_args()
    items = [i for i in dataset(a.data_rev, a.limit_per_group) if i["split"] == a.split]
    out = pathlib.Path("judge-calibration")
    out.mkdir(exist_ok=True)
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        res = list(ex.map(lambda it: run(it, a.data_rev), items))
    with open(out / f"{a.split}.jsonl", "w", encoding="utf-8") as f:
        for r in res:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    fails = [r for r in res if r["label"] == "FAIL"]
    passes = [r for r in res if r["label"] == "PASS"]
    missed = [r["path"] for r in fails if r["judge"]["verdict"] != "FAIL"]
    agree = sum(r["judge"]["verdict"] == "PASS" for r in passes)
    print(f"{a.split}: {len(res)} прогонов, FAIL {len(fails)}, PASS {len(passes)}")
    print(f"FAIL найдены: {len(fails) - len(missed)}/{len(fails)}; пропущены: {missed}")
    print(f"Согласие по PASS: {agree}/{len(passes)} = {agree / max(len(passes), 1):.0%}")
    for r in passes:
        if r["judge"]["verdict"] != "PASS":
            print("ложный FAIL:", r["path"], r["judge"].get("error", ""))


if __name__ == "__main__":
    main()
