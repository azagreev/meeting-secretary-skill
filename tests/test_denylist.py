import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock
import unicodedata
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

    def test_yo_and_nfd_folded(self):
        terms = cd.load_terms("Запретилёв\nЙцук")
        self.assertEqual(cd.scan_bytes("запретилев".encode(), terms), [("", [1])])
        nfd = unicodedata.normalize("NFD", "йцук")
        self.assertEqual(cd.scan_bytes(nfd.encode(), terms), [("", [2])])

    def test_utf16_text_scanned(self):
        self.assertEqual(cd.scan_bytes("Сказал Запретилов".encode("utf-16"), self.terms), [("", [1])])
        self.assertEqual(cd.scan_bytes("Qwertcorp".encode("utf-16-le"), self.terms), [("", [2])])

    def test_unreadable_entry_keeps_other_hits(self):
        data = bytearray(zipped({"a.md": "Запретилов", "b.md": "x" * 2000}))
        # Портим сжатые данные второй записи: CRC не сойдётся.
        pos = data.rfind(b"x" * 10)
        if pos == -1:
            with ZipFile(io.BytesIO(bytes(data))) as z:
                info = z.getinfo("b.md")
            pos = info.header_offset + 30 + len("b.md") + 2
        data[pos] ^= 0xFF
        hits = cd.scan_bytes(bytes(data), self.terms)
        self.assertIn(("a.md", [1]), hits)
        self.assertIn(("b.md", [cd.UNREADABLE]), hits)

    def test_cp866_entry_name(self):
        buf = io.BytesIO()
        with ZipFile(buf, "w") as z:
            z.writestr("x.md", "чисто")
        raw = bytearray(buf.getvalue())
        name = "Запретилов.md".encode("cp866")
        raw = raw.replace(b"x.md", name[:4], 2)  # одинаковая длина не нужна: проверяем декодер имени
        info = type("I", (), {"flag_bits": 0, "filename": name.decode("cp437")})()
        self.assertEqual(cd.entry_name(info), "Запретилов.md")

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

    def test_same_blob_under_two_paths(self):
        self.commit({".gitkeep": ""})
        self.commit({"docs/Запретилов.md": ""})
        code, out = run_main([str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("<путь скрыт>", out)
        self.assertNotIn("запретилов", out.casefold())

    def test_commit_message_scanned(self):
        self.commit({"a.md": "чисто"})
        self.git("commit", "--allow-empty", "-qm", "правки по встрече с Запретиловым")
        code, out = run_main([str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("коммит", out)
        self.assertNotIn("запретилов", out.casefold())

    def test_missing_list(self):
        self.commit({"a.md": "Запретилов"})
        self.assertEqual(run_main([str(self.root)], terms="")[0], 0)
        self.assertEqual(run_main([str(self.root), "--require"], terms="\n# пусто\n")[0], 2)


class WorkflowTests(unittest.TestCase):
    def test_ci_and_release_run_check(self):
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertIn("MS_DENYLIST: ${{ secrets.MS_DENYLIST }}", ci)
        self.assertIn("python scripts/check_denylist.py", ci)
        self.assertIn("--require", ci.split("denylist:")[1])
        self.assertIn("fetch-depth: 0", ci)
        release = (ROOT / ".github/workflows/release.yml").read_text()
        verify = release.split("\n  publish:")[0]
        self.assertIn("python scripts/check_denylist.py --require", verify)
        self.assertIn("MS_DENYLIST: ${{ secrets.MS_DENYLIST }}", verify)


if __name__ == "__main__":
    unittest.main()
