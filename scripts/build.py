"""Deterministic offline release archives; no external dependencies."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {"__pycache__", ".pytest_cache", "local-results", ".venv"}

def identity(root=ROOT):
    manifest = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    name, version = manifest["name"], manifest["version"]
    if not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", name):
        raise ValueError("Invalid plugin name")
    if not re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?", version):
        raise ValueError("Invalid release version")
    return name, version

def collect(root, entries):
    result = set()
    for entry in entries:
        path = root / entry
        if path.is_symlink() or not path.exists():
            raise ValueError(f"Missing or symlink: {entry}")
        for item in ([path] if path.is_file() else path.rglob("*")):
            rel = item.relative_to(root)
            if set(rel.parts) & EXCLUDED:
                continue
            if item.is_symlink():
                raise ValueError(f"Symlink in package: {rel}")
            if item.is_file() and item.suffix not in {".pyc", ".pyo"}:
                result.add(rel.as_posix())
    return sorted(result)

def archive(root, path, entries, prefix=""):
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in collect(root, entries):
            info = ZipInfo(prefix + rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = ZIP_DEFLATED
            zf.writestr(info, (root / rel).read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)

def build(root=ROOT, out=None):
    name, version = identity(root)
    out = Path(out) if out is not None else root / "dist"
    out.mkdir(parents=True, exist_ok=True)
    # Архивы прошлых версий в той же папке не оставляем: их уже копировали в релиз-кандидат вместе с текущими.
    own = re.compile(rf"{re.escape(name)}-(tests-)?\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?\.zip")
    for stale in [*(p for p in out.glob(f"{name}-*.zip") if own.fullmatch(p.name)), out / "SHA256SUMS"]:
        stale.unlink(missing_ok=True)
    plugin = out / f"{name}-{version}.zip"
    tests = out / f"{name}-tests-{version}.zip"
    archive(root, plugin, ["plugin.json", ".codex-plugin/plugin.json", "assets", "skills"], prefix=f"{name}/")
    archive(root, tests, ["tests", "scripts/build.py", "scripts/generate_long_fixture.py", "scripts/check_regression_report.py", "scripts/check_denylist.py", "scripts/check_step1_structure.py", "LICENSE"])
    checksum = out / "SHA256SUMS"
    checksum.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in (plugin, tests)), encoding="utf-8", newline="\n")
    return plugin, tests, checksum

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    for result in build(out=args.output):
        print(result)
