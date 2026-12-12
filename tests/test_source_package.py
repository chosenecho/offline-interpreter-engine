import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from package_source import NAME, REQUIRED, check_text, clean_head, export, verify_source


class SourcePackageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "engine"
        self.root.mkdir()
        self.path = self.root.parent / "source.zip"
        self.git("init", "-q")
        for name in REQUIRED:
            dest = self.root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"committed\n")
        self.git("add", ".")
        self.git("commit", "-qm", "source")
        self.revision = clean_head(self.root)

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, "-c", "core.autocrlf=false",
                        "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", *args], check=True)

    def test_clean_exact_export(self):
        self.assertEqual(export(self.path, self.revision, self.root), len(REQUIRED))
        with self.assertRaises(FileExistsError):
            export(self.path, self.revision, self.root)
        with zipfile.ZipFile(self.path) as src:
            self.assertEqual(src.comment.decode(), self.revision)
            self.assertEqual(src.read(NAME + "/LICENSE"), b"committed\n")
        (self.root / "untracked.pcm").write_bytes(b"sample")
        with self.assertRaisesRegex(ValueError, "Commit changes"):
            clean_head(self.root)

    def test_compare_contents_and_revision(self):
        for error in ("modified", "omitted", "extra", "revision"):
            with self.subTest(error=error):
                with zipfile.ZipFile(self.path, "w") as z:
                    z.comment = b"incorrect" if error == "revision" else self.revision.encode()
                    for name in REQUIRED:
                        if error == "omitted" and name == "LICENSE":
                            continue
                        data = b"changed" if error == "modified" and name == "LICENSE" else b"committed\n"
                        z.writestr(NAME + "/" + name, data)
                    if error == "extra":
                        z.writestr(NAME + "/unexpected.md", b"extra")
                with self.assertRaises(ValueError):
                    verify_source(self.path, self.revision, self.root)

    def test_binary_and_local_assets_are_rejected(self):
        for name, data in [("lib.so", b"library"), ("opaque.txt", b"a\0b"), ("app.har", b"package"),
                           ("weights.gguf", b"model"), ("sample.pcm", b"audio"),
                           ("local.properties", b"local"), ("config.json", b"-----BEGIN " + b"PRIVATE KEY-----")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                check_text(name, data)
