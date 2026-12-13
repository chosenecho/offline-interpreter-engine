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
from package_preview import inspect_elf
from prepare_harmony_tests import prepare as prepare_harmony_tests
from score_replay import add_score_flags, check_gates, cmd_score, score_single_file


class ToolsTest(unittest.TestCase):
    def test_qualification_requires_distinct_complete_runs_and_matching_backend(self):
        from qualify_replay import qualify, SINGLE, DIALOG
        with tempfile.TemporaryDirectory() as tmp, patch("qualify_replay.check_gates", return_value=[]) as gate:
            runs = [Path(tmp) / str(i) / "q4_k_m" for i in range(3)]
            for i, run in enumerate(runs):
                run.mkdir(parents=True)
                (run / "status.json").write_text(json.dumps(dict(asrBackend="(asr-cpu)", translatorBackend="(mt-cpu)")))
                rows = [dict(fileName=name, wer=0, der=0, targetLang="zh", refSentenceP90LatencyMs=10,
                             maxE2eLatencyMs=20) for name in (SINGLE, DIALOG)]
                (run / "result.json").write_text(json.dumps(dict(savedAtMs=i, results=rows)))
            self.assertEqual(qualify(runs, "cpu"), [])
            self.assertTrue(gate.call_args.args[1].gate_require_ref_boundaries)
            self.assertTrue(qualify(runs[:2], "cpu"))
            self.assertTrue(qualify(runs + runs, "cpu"))
            self.assertTrue(qualify(runs, "kleidiai"))
            (runs[-1] / "result.json").write_text(json.dumps(dict(savedAtMs=2, results=rows[:1])))
            self.assertTrue(qualify(runs, "cpu"))

    def test_hap_test_project_is_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "liboi_tests.so"
            binary.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0")
            project = root / "shell"
            args = (root, project, "org.example.validation", "arm64-v8a")
            prepare_harmony_tests(*args)
            module = json.loads((project / "entry/src/main/module.json5").read_text(encoding="utf-8"))
            self.assertNotIn("requestPermissions", module["module"])
            profile = json.loads((project / "build-profile.json5").read_text(encoding="utf-8"))
            self.assertEqual(profile["app"]["signingConfigs"], [])
            self.assertEqual([f.relative_to(project).as_posix() for f in project.rglob("*.so")],
                             ["entry/libs/arm64-v8a/liboi_tests.so"])
            self.assertFalse(list(project.rglob("*.har")))
            self.assertEqual((project / "entry/libs/arm64-v8a/liboi_tests.so").read_bytes(), binary.read_bytes())
            with self.assertRaises(FileExistsError):
                prepare_harmony_tests(*args)

    def test_hap_rejects_bad_inputs_before_creating_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "liboi_tests.so").write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                prepare_harmony_tests(root, root / "bad", "../invalid", "arm64-v8a")
            with self.assertRaises(RuntimeError):
                prepare_harmony_tests(root, root / "bad", "org.example.validation", "arm64-v8a")
            self.assertFalse((root / "bad").exists())

    def test_runtime_dependency_inventory(self):
        runtime = Path(__file__)
        output = ("0x1 (NEEDED) Shared library: [libc++_shared.so]\n"
                  "0x1 (NEEDED) Shared library: [libc.so]\n")
        with patch("package_preview.subprocess.check_output", return_value=output):
            with self.assertRaisesRegex(ValueError, "unaccounted"):
                inspect_elf("llvm-readelf", runtime, "ohos", set())
            entry = inspect_elf("llvm-readelf", runtime, "ohos", {"libc++_shared.so"})
            self.assertEqual(entry["needed"], ["libc++_shared.so", "libc.so"])
            self.assertEqual(entry["sha256"], hashlib.sha256(runtime.read_bytes()).hexdigest())
        with patch("package_preview.subprocess.check_output", return_value="no dynamic section"):
            with self.assertRaisesRegex(ValueError, "Could not read"):
                inspect_elf("llvm-readelf", runtime, "ohos", set())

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
            for name in ["sample.pcm", "libonnxruntime.so", "libc++_shared.so", "interpreter_probe"]:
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
                    transfers = [str(call.args[0][-1]) for call in run.call_args_list]
                    self.assertEqual(sum(s.endswith("/libc++_shared.so") for s in transfers),
                                     int(platform == "ohos"))
                    self.assertTrue(any("LD_LIBRARY_PATH=/data/local/tmp/oi-replay-" in s for s in transfers))
                    self.assertIn("rm -rf /data/local/tmp/oi-replay-", run.call_args.args[0][-1])
                    with self.assertRaises(FileExistsError):
                        run_replay(args)

    def test_ohos_missing_cpp_runtime_before_transport(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name in ["libonnxruntime.so", "interpreter_probe"]:
                (root / name).write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0")
            args = argparse.Namespace(platform="ohos", serial="test", tool=None, directory=root,
                                      runtime=root / "libonnxruntime.so", abi="arm64-v8a")
            with patch("device_replay.subprocess.run") as run:
                with self.assertRaisesRegex(FileNotFoundError, r"libc\+\+_shared\.so"):
                    run_replay(args)
                run.assert_not_called()

    def test_headphone_sequence(self):
        from benchmark_matrix import check_playback
        rows = [f"{rate} {i} COMPLETED drained 100" for rate in (1, 1.4) for i in range(8)]
        check_playback(rows)
        for broken in (rows[:-1], rows[::-1], rows[:1] * 12,
                       [rows[0].replace("COMPLETED drained", "CANCELLED replaced")] + rows[1:]):
            with self.assertRaises(ValueError):
                check_playback(broken)

    def test_speech_coverage_gate(self):
        parser = argparse.ArgumentParser()
        add_score_flags(parser)
        args = parser.parse_args(["--gate-require-speech"])
        def errors(tts):
            row = score_single_file({"fileName": "test.pcm", "turns": [], "tts": tts}, None)
            return [msg for msg in check_gates(row, args) if "speech output" in msg or "speech input" in msg]
        self.assertTrue(errors(None))
        self.assertTrue(errors(dict(clauseCount=1, audioTotalMs=123)))
        self.assertTrue(errors(dict(clauseCount=1, audioTotalMs=123, translationChars=10, synthesizedChars=8)))
        self.assertFalse(errors(dict(clauseCount=1, audioTotalMs=123, translationChars=10, synthesizedChars=10)))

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

    def test_decoder_preference(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def entry(name):
                return dict(component="asr_decoder", path=name, required=True, source="fixture",
                            bytes=2, sha256=hashlib.sha256(name.encode()).hexdigest())
            q4 = entry("q4")
            q4["fallback"] = entry("q8")
            (root / "q8").write_bytes(b"q8")
            self.assertEqual(check(root, [q4]), [])
            self.assertTrue(check(root, [q4], decoder="q4_k_m"))
            (root / "q4").write_bytes(b"xx")
            self.assertTrue(check(root, [q4]))
            self.assertEqual(check(root, [q4], decoder="q8_0"), [])
            (root / "q4").write_bytes(b"q4")
            (root / "q8").unlink()
            self.assertEqual(check(root, [q4]), [])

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

    def test_same_words_shifted_boundary(self):
        ref = {"sentences": [
            {"text": "They agreed.", "speaker": "A", "start_ms": 0, "end_ms": 1200},
            {"text": "According to Sam, profits rose.", "speaker": "A", "start_ms": 1300, "end_ms": 3700}]}
        parser = argparse.ArgumentParser()
        add_score_flags(parser)
        args = parser.parse_args(["--gate", "--gate-require-ref-boundaries"])
        def score(parts):
            return score_single_file({"turns": [{"source": p, "translation": "好"} for p in parts]}, ref)
        shifted = score(["They agreed, according to Sam.", "Profits rose."])
        self.assertEqual(shifted["wer"], 0)
        self.assertEqual((shifted["missingRefBoundaries"], shifted["extraTurnBoundaries"]), (1, 1))
        self.assertTrue(any("missingRefBoundaries" in msg for msg in check_gates(shifted, args)))
        exact = score(["They agreed.", "According to Sam,", "profits rose."])
        self.assertEqual((exact["missingRefBoundaries"], exact["extraTurnBoundaries"]), (0, 1))
        self.assertFalse(any("missingRefBoundaries" in msg for msg in check_gates(exact, args)))
        changed = score(["They agreed.", "According to Jane, profits rose."])
        self.assertIsNone(changed["missingRefBoundaries"])
        self.assertTrue(any("missingRefBoundaries" in msg for msg in check_gates(changed, args)))
