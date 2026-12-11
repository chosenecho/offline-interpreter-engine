import hashlib
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from prepare_models import prepare


def fingerprint(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


class PrepareModelsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.out = self.root / "models"
        (self.root / "encoder.onnx").write_bytes(b"ASR")
        (self.cache / "vad.onnx").write_bytes(b"VAD")
        self.manifest = {"files": [
            dict(path="asr/encoder.onnx", component="asr_encoder", required=True, **fingerprint(b"ASR")),
            dict(path="vad/vad.onnx", component="vad", source="https://example.org/vad.onnx",
                 required=True, **fingerprint(b"VAD")),
            dict(path="tts/tokens.txt", component="tts", source="https://example.org/speech.tar.bz2",
                 required=False, **fingerprint(b"abc"))
        ], "archives": {}}

    def archive(self, link=False):
        path = self.cache / "speech.tar.bz2"
        with tarfile.open(path, "w:bz2") as tar:
            for filename in ("../../unrelated.txt", "speech/tokens.txt"):
                info = tarfile.TarInfo(filename)
                info.size = 3
                if link:
                    info.type = tarfile.SYMTYPE
                    info.linkname = "other"
                    info.size = 0
                tar.addfile(info, io.BytesIO(b"abc"))
        self.manifest["archives"][path.name] = fingerprint(path.read_bytes())

    def test_offline_and_existing_output(self):
        self.archive()
        with patch("prepare_models.subprocess.run") as download:
            prepare(self.manifest, self.out, self.root, self.cache, tts=True)
            download.assert_not_called()
        self.assertEqual((self.out / "tts/tokens.txt").read_bytes(), b"abc")
        self.assertEqual(len([p for p in self.out.rglob("*") if p.is_file()]), 3)
        self.assertFalse(list(self.root.rglob("unrelated.txt")))
        with self.assertRaises(FileExistsError):
            prepare(self.manifest, self.out, self.root, self.cache)

    def test_missing_source_needs_opt_in(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            prepare(self.manifest, self.out, self.root, self.out / "cache")
        (self.cache / "vad.onnx").unlink()
        with patch("prepare_models.subprocess.run") as download:
            with self.assertRaisesRegex(ValueError, "Missing"):
                prepare(self.manifest, self.out, self.root, self.cache)
            self.assertFalse(self.out.exists())
            download.assert_not_called()

            def fetch(args, **kwargs):
                Path(args[args.index("--output") + 1]).write_bytes(b"VAD")
            download.side_effect = fetch
            prepare(self.manifest, self.out, self.root, self.cache, download=True)
            self.assertFalse((self.out / "tts").exists())
            self.assertEqual((self.out / "vad/vad.onnx").read_bytes(), b"VAD")

    def test_corrupt_cache_is_not_overwritten(self):
        path = self.cache / "vad.onnx"
        path.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            prepare(self.manifest, self.out, self.root, self.cache, download=True)
        self.assertEqual(path.read_bytes(), b"bad")
        self.assertFalse(self.out.exists())

    def test_reject_link_member(self):
        self.archive(link=True)
        with self.assertRaisesRegex(ValueError, "Unexpected member"):
            prepare(self.manifest, self.out, self.root, self.cache, tts=True)
        self.assertFalse(self.out.exists())

    def test_damaged_archive(self):
        self.archive()
        (self.cache / "speech.tar.bz2").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "wrong size"):
            prepare(self.manifest, self.out, self.root, self.cache, tts=True)
        self.assertFalse(self.out.exists())
