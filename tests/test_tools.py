import argparse
import hashlib
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from build import check_elf
from check_models import MANIFEST, check
from device_replay import run_replay
from offline_smoke import audit
from score_replay import add_score_flags, check_gates, cmd_score, score_single_file


class ToolsTest(unittest.TestCase):
    def test_offline_trace(self):
        startup = ['123 execve("app", [], []) = 0', '123 openat(AT_FDCWD, "model", O_RDONLY) = 3']
        writes = ['123 openat(AT_FDCWD, "model.opt.tmp", O_WRONLY|O_CREAT, 0644) = 4',
                  '123 rename("model.opt.tmp", "model.opt") = 0']
        audit(startup + writes, {"model.opt"})
        with self.assertRaises(ValueError):
            audit(startup + writes, set())
        with self.assertRaises(ValueError):
            audit([], set())
        for line in ['123 socket(AF_INET, SOCK_STREAM, 0) = -1',
                     '123 openat(AT_FDCWD, "private.pcm", O_CREAT|O_WRONLY, 0644) = 5',
                     '123 rename("model.opt.tmp", "private.pcm") = 0']:
            with self.assertRaises(ValueError):
                audit(startup + [line], {"model.opt"})

    def test_replay_transport(self):
        def execute(cmd, **kwargs):
            if "pull" in cmd or "recv" in cmd:
                Path(cmd[-1]).write_text('{"fileName":"sample.pcm","turns":[{}]}')
            return argparse.Namespace(stdout=b"OI_EXIT=0\n")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ["sample.pcm", "libonnxruntime.so", "interpreter_probe"]:
                (root / name).write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0")
            for platform in ["android", "ohos"]:
                args = argparse.Namespace(platform=platform, serial="test", tool=None,
                    directory=root, runtime=root / "libonnxruntime.so", abi="arm64-v8a", models=root,
                    reports=root / platform, input=[root / "sample.pcm"], target="zh", tts=True,
                    repeat=2, timeout=30)
                with patch("device_replay.check", return_value=[]), patch(
                        "device_replay.subprocess.run", side_effect=execute) as run:
                    run_replay(args)
                    self.assertTrue((args.reports / "run-2/sample.metrics.json").is_file())
                    self.assertIn("rm -rf /data/local/tmp/oi-replay-", run.call_args.args[0][-1])
                    with self.assertRaises(FileExistsError):
                        run_replay(args)

    def test_empty_speech_fails_gate(self):
        parser = argparse.ArgumentParser()
        add_score_flags(parser)
        row = score_single_file({"fileName": "empty.pcm", "turns": []}, None)
        self.assertTrue(check_gates(row, parser.parse_args([])))

    def test_baseline_must_match(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.metrics.json").write_text('{"fileName":"a.pcm"}')
            base = root / "base.json"
            args = argparse.Namespace(metrics_dir=d, fixtures_dir=d, baseline=base)
            with self.assertRaises(FileNotFoundError):
                cmd_score(args)
            base.write_text('{"results":[]}')
            with self.assertRaisesRegex(ValueError, "a.pcm"):
                cmd_score(args)

    def test_manifest(self):
        files = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
        self.assertEqual(len({item["path"] for item in files}), 10)
        header = (MANIFEST.parents[1] / "include/offline_ai/model_paths.h").read_text(encoding="utf-8")
        for entry in files:
            self.assertIn(Path(entry["path"]).name, header)
            self.assertRegex(entry["sha256"], "^[0-9a-f]{64}$")
            self.assertTrue(entry["bytes"] > 0)

    def test_integrity(self):
        files = [dict(component="tts", path="tokens.txt", required=False, source="test",
                      bytes=3, sha256=hashlib.sha256(b"abc").hexdigest())]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(check(root, files), [])
            self.assertIn("missing", check(root, files, True)[0])
            (root / "tokens.txt").write_bytes(b"xyz")
            self.assertIn("SHA-256", check(root, files, True)[0])
            (root / "tokens.txt").write_bytes(b"abc")
            self.assertEqual(check(root, files, True), [])

    def test_architecture(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "binary"
            path.write_bytes(b"not ELF")
            with self.assertRaises(RuntimeError):
                check_elf(path, "arm64-v8a")

    def test_scoring(self):
        row = score_single_file({"fileName": "test.pcm", "turnCount": 1,
                                 "turns": [{"source": "hello", "translation": ""}]}, None)
        self.assertEqual(row["untranslatedTurns"], 1)
        self.assertIsNone(row["wer"])
        self.assertIsNone(row["der"])
