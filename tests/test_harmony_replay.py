import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from harmony_replay import Device, DIALOG, SINGLE, ROOT, collect, digest, inputs
from prepare_harmony_tests import prepare


class HarmonyReplayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.args = argparse.Namespace(serial="demo", tool="hdc", bundle="org.test.validation",
            fixtures=self.root, reports=self.root / "result", mode="speaker", run_id="123", max_gap=60)
        self.device = Device(self.args)
        for i, name in enumerate((SINGLE, DIALOG), 1):
            pcm = self.root / name
            pcm.write_bytes(bytes(192000))
            pcm.with_suffix(".ref.json").write_text(json.dumps(dict(fileName=name, sampleRate=16000,
                durationMs=6000, expectedSpeakers=i, sentences=[
                    dict(speaker="A", text="Hi", start_ms=50, end_ms=1800),
                    dict(speaker="B", text="Hello", start_ms=2000, end_ms=5000)])))

    def test_optional_hap_checks_both_runtimes(self):
        binary = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0"
        for name in ("liboi_tests.so", "libonnxruntime.so", "libc++_shared.so"):
            (self.root / name).write_bytes(binary)
        (self.root / "NOTICE.txt").write_text("test")
        out = self.root / "project"
        args = self.root, out, self.args.bundle, "arm64-v8a"
        with self.assertRaisesRegex(ValueError, "together"):
            prepare(*args, self.root)
        with self.assertRaisesRegex(ValueError, "runtime"):
            prepare(*args, self.root, self.root)
        self.assertFalse(out.exists())
        libs = {"ohos/arm64-v8a/" + name: hashlib.sha256(binary).hexdigest()
                for name in ("libonnxruntime.so", "libc++_shared.so")}
        lock = dict(librarySha256=libs, noticeSha256={"ohos-native.txt": digest(self.root / "NOTICE.txt")})
        path = self.root / "lock.json"
        path.write_text(json.dumps(lock))
        with patch("prepare_harmony_tests.RUNTIME_LOCK", path), patch(
                "prepare_harmony_tests.render", return_value=b"notice"):
            prepare(*args, self.root, self.root)
        self.assertEqual(len(list(out.rglob("*.so"))), 3)
        main = out / "entry/src/main"
        self.assertIn("true", (main / "ets/ValidationConfig.ets").read_text())
        self.assertNotIn("requestPermissions", json.loads((main / "module.json5").read_text(encoding="utf-8"))["module"])
        self.assertEqual((main / "resources/rawfile/offline_interpreter_notices.txt").read_bytes(), b"notice")
        self.assertFalse(list(out.rglob("*.pcm")))

    def test_stage_is_scoped_and_checks_digests(self):
        model = self.root / "model/weights.gguf"
        model.parent.mkdir()
        model.write_bytes(b"test")
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps(dict(files=[dict(path="model/weights.gguf", required=True,
                                                       bytes=4, sha256=digest(model))])))
        with patch("harmony_replay.MANIFEST", manifest):
            files = inputs(self.root, self.root)
        self.device.run = Mock()
        self.device.shell = Mock(side_effect=["absent", "", "", ""])
        self.device.remote_digest = Mock(side_effect=[item[1] for item in files.values()])
        self.device.stage(files)
        self.assertEqual(self.device.run.call_count, 3)
        for call in self.device.run.call_args_list:
            self.assertEqual(call.args[:4], ("file", "send", "-b", self.args.bundle))
            self.assertIn("/oi-upload-", call.args[-1])
        self.assertTrue(self.device.shell.call_args.args[0].endswith(" " + ROOT))
        self.device.shell = Mock(return_value="present")
        self.device.run.reset_mock()
        self.device.remote_digest = Mock(return_value="wrong")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.device.stage(files)
        self.device.run.assert_not_called()
        self.device.shell.assert_called_once()

    def test_fetch_detects_changes(self):
        src = self.root / DIALOG
        self.device.remote_digest = Mock(side_effect=[digest(src), "changed"])
        self.device.run = Mock()
        with self.assertRaisesRegex(ValueError, "changed"):
            self.device.fetch(ROOT + "/run-123.jsonl", src)

    def test_collect_and_reject_invalid_identifier(self):
        def fetch(remote, local):
            enabled = remote.endswith("-on.json")
            data = dict(filter=enabled, inputFrames=96000,
                        cards=[dict(id=1, originalText="Hi"), dict(id=2, originalText="Hello")],
                        audio=[dict(id=i, frames=640, firstMs=1000, signalMs=1050)
                               for i in ([2] if enabled else [1, 2])])
            local.write_text(json.dumps(data))
        self.device.fetch = Mock(side_effect=fetch)
        self.device.remote_digest = Mock(return_value=digest(self.root / DIALOG))
        collect(self.device, self.args)
        self.assertTrue(json.loads((self.args.reports / "summary.json").read_text())["passed"])
        self.assertEqual(self.device.fetch.call_count, 2)
        self.args.run_id = "../invalid"
        with self.assertRaisesRegex(ValueError, "numeric"):
            collect(self.device, self.args)
        self.assertEqual(self.device.fetch.call_count, 2)
