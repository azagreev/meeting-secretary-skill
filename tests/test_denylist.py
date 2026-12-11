import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_denylist as cd  # noqa: E402

# Синтетические запреты: настоящих имён в тестах быть не должно.
TERMS = "# комментарий\nЗапретилов\n\nQwertcorp\n"


def zipped(files):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def run_main(args, terms=TERMS):
    out = io.StringIO()
    with mock.patch.dict(os.environ, {cd.ENV: terms}), redirect_stdout(out):
        code = cd.main(args)
    return code, out.getvalue()


class ScanBytesTests(unittest.TestCase):
    terms = cd.load_terms(TERMS)

    def test_terms_skip_comments_and_blanks(self):
        self.assertEqual(self.terms, ["запретилов", "qwertcorp"])

    def test_case_insensitive_substring(self):
        self.assertEqual(cd.scan_bytes("Задача ЗАПРЕТИЛОВУ".encode(), self.terms), [("", [1])])

    def test_nested_zip(self):
        inner = zipped({"fixtures/a.md": "встреча с qwertcorp"})
        outer = zipped({"pkg/tests.zip": inner, "pkg/ok.md": "чисто"})
        self.assertEqual(cd.scan_bytes(outer, self.terms), [("pkg/tests.zip/fixtures/a.md", [2])])

    def test_hidden_entry_name(self):
        hits = cd.scan_bytes(zipped({"Запретилов.md": "чисто"}), self.terms)
        self.assertEqual(hits, [("<имя внутри архива скрыто>", [1])])

    def test_binary_skipped(self):
        self.assertEqual(cd.scan_bytes(b"\x89PNG\0\0qwertcorp", self.terms), [])

    def test_clean(self):
        self.assertEqual(cd.scan_bytes(zipped({"a.md": "чисто"}), self.terms), [])


class RepoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def commit(self, files, remove=()):
        for name, data in files.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data if isinstance(data, bytes) else data.encode())
        for name in remove:
            self.git("rm", "-q", name)
        self.git("add", "-A")
        self.git("commit", "-qm", "c", "--allow-empty")

    def test_clean_repo(self):
        self.commit({"a.md": "чисто"})
        code, out = run_main([str(self.root)])
        self.assertEqual(code, 0, out)

    def test_removed_file_still_found_in_history(self):
        self.commit({"rc/tests.zip": zipped({"f.md": "Запретилов сказал"})})
        self.commit({"a.md": "чисто"}, remove=["rc/tests.zip"])
        code, out = run_main([str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("rc/tests.zip", out)
        self.assertIn("f.md", out)

    def test_output_never_shows_terms(self):
        self.commit({"docs/Qwertcorp-notes.md": "Запретилов", "b.md": "qwertcorp"})
        code, out = run_main([str(self.root)])
        self.assertEqual(code, 1)
        self.assertNotIn("запретилов", out.casefold())
        self.assertNotIn("qwertcorp", out.casefold())
        self.assertIn("<путь скрыт", out)

    def test_missing_list(self):
        self.commit({"a.md": "Запретилов"})
        self.assertEqual(run_main([str(self.root)], terms="")[0], 0)
        self.assertEqual(run_main([str(self.root), "--require"], terms="\n# пусто\n")[0], 2)


class WorkflowTests(unittest.TestCase):
    def test_ci_and_release_run_check(self):
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertIn("MS_DENYLIST: ${{ secrets.MS_DENYLIST }}", ci)
        self.assertIn("python scripts/check_denylist.py\n", ci)
        self.assertIn("fetch-depth: 0", ci)
        release = (ROOT / ".github/workflows/release.yml").read_text()
        verify = release.split("\n  publish:")[0]
        self.assertIn("python scripts/check_denylist.py --require", verify)
        self.assertIn("MS_DENYLIST: ${{ secrets.MS_DENYLIST }}", verify)


if __name__ == "__main__":
    unittest.main()
