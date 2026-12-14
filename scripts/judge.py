"""LLM-судья для слоя 2 оракула (tests/METHODOLOGY.md, раздел 7).

Судья — другая модель, чем испытуемая. По умолчанию DeepSeek через OpenAI-совместимый API
(переменные JUDGE_BASE_URL, JUDGE_API_KEY, JUDGE_MODEL). Промпт — tests/judge/prompt.md;
при его смене прежние оценки несравнимы с новыми.

Вход — полный ответ прогона в формате docs/regression/raw/<версия>/<платформа>/<ID>-<n>.md.
Строки между заголовком и «## Ход 1» (вердикт человека) судье не передаются.
Критерий, список критических нарушений и текст навыка берутся из --rev (git-ревизия версии прогона),
по умолчанию — из рабочего дерева.

Использование:
  python scripts/judge.py docs/regression/raw/1.2.3/codex/G14-1.md [...] [--rev <commit>] [--out judge-out/]
Печатает по строке на файл: путь, вердикт судьи, uncertain. Полный JSON — в --out.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROMPT = ROOT / "tests/judge/prompt.md"


def read(rev, path):
    if rev:
        return subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:{path}"], check=True,
                              capture_output=True, text=True).stdout
    return (ROOT / path).read_text(encoding="utf-8")


def strip_verdict(text):
    """Убирает вердикт человека: всё между первой строкой и «## Ход 1»."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("## Ход 1"):
            return "\n".join([lines[0], ""] + lines[i:])
    return text


def critical_list(mr):
    m = re.search(r"## Критические нарушения[^\n]*\n(.*?)\n## ", mr, re.S)
    return m.group(1).strip() if m else ""


def build_messages(raw_text, sid, rev):
    expected = json.loads(read(rev, "tests/expected/scenarios.json"))["scenarios"][sid]
    skill = read(rev, "skills/meeting-secretary/SKILL.md")
    mr = read(rev, "tests/manual-regression.md")
    system = PROMPT.read_text(encoding="utf-8")
    user = (f"<навык>\n{skill}\n</навык>\n\n<сценарий id=\"{sid}\">\n{expected['criteria']}\n</сценарий>\n\n"
            f"<критические_нарушения>\n{critical_list(mr)}\n</критические_нарушения>\n\n"
            f"<диалог>\n{strip_verdict(raw_text)}\n</диалог>\n\nВерни JSON.")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def call(messages):
    base = os.environ.get("JUDGE_BASE_URL", "https://api.deepseek.com")
    body = {"model": os.environ.get("JUDGE_MODEL", "deepseek-v4-pro"), "messages": messages,
            "response_format": {"type": "json_object"}, "temperature": 0}
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + os.environ.get("JUDGE_API_KEY", "dummy")})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(json.loads(r.read())["choices"][0]["message"]["content"])
        except Exception as e:  # сеть или невалидный JSON — повтор
            if attempt == 3:
                raise
            time.sleep(2 ** attempt * 5)


def judge(path, rev=None, raw_text=None):
    path = pathlib.Path(path)
    sid = re.match(r"([A-Z]\d\d)-", path.name).group(1)
    text = raw_text if raw_text is not None else path.read_text(encoding="utf-8")
    result = call(build_messages(text, sid, rev))
    if result.get("verdict") not in ("PASS", "FAIL"):
        return {"verdict": "FAIL", "uncertain": True, "error": "нет вердикта", "raw": result}
    # Цитата FAIL должна найтись в ответе дословно (без учёта пробелов и разметки), иначе вердикт
    # проверяет человек: судья мог пересказать или склеить фрагменты.
    norm = lambda s: re.sub(r"[\s|*]+", " ", s).strip()
    answer = norm(strip_verdict(text))
    for c in result.get("conditions", []):
        c["quote_found"] = bool(c.get("quote")) and norm(c["quote"]) in answer
        if c.get("verdict") == "FAIL" and not c["quote_found"]:
            result["uncertain"] = True
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--rev")
    ap.add_argument("--out", default="judge-out")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for f in a.files:
        res = judge(f, a.rev)
        (out / (pathlib.Path(f).stem + ".json")).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f, res["verdict"], "uncertain" if res.get("uncertain") else "")


if __name__ == "__main__":
    sys.exit(main())
