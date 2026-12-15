import argparse
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from uuid import uuid4
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from benchmark_matrix import collect
from qualify_replay import qualify, SINGLE, DIALOG
from score_replay import add_score_flags, cmd_score


class QualificationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runs = [Path(tmp.name) / str(i) / "q4_k_m" for i in range(3)]
        for run in self.runs:
            run.mkdir(parents=True)
            self.write(run, str(uuid4()))

    def write(self, run, uid, speech=False, chars=10, extra=()):
        state = dict(runId=uid, asrBackend="(asr-cpu)", translatorBackend="(mt-cpu)")
        (run / "status.json").write_text(json.dumps(state))
        for name in (SINGLE, DIALOG):
            stem = Path(name).stem
            turn = dict(source="hello world", translation="hi", speakerId="one",
                        audioStartMs=0, audioEndMs=1500, translationDoneRelMs=1600)
            ref = dict(text=turn["source"], start_ms=0, end_ms=1500, speaker="one")
            data = dict(fileName=name, targetLang="zh", turns=[turn], runId=uid, speechRequired=speech)
            if speech and chars is not None:
                data["tts"] = dict(clauseCount=1, audioTotalMs=200, translationChars=10, synthesizedChars=chars)
            (run / (stem + ".metrics.json")).write_text(json.dumps(data))
            (run / (stem + ".ref.json")).write_text(json.dumps(dict(sentences=[ref])))
        parser = argparse.ArgumentParser()
        add_score_flags(parser)
        flags = ["--metrics-dir", str(run), "--gate", "--gate-require-ref-boundaries",
                 "--save-baseline", str(run / "result.json"), *extra]
        if speech:
            flags.append("--gate-require-speech")
        args = parser.parse_args(flags)
        args.fixtures_dir = run
        with redirect_stdout(io.StringIO()):
            cmd_score(args)

    def edit(self, index, **updates):
        path = self.runs[index] / "result.json"
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        snapshot.update(updates)
        path.write_text(json.dumps(snapshot))
        return snapshot

    def test_distinct_complete_runs(self):
        for i in range(3):
            self.edit(i, savedAtMs=1)
        self.assertEqual(qualify(self.runs, "cpu"), [])
        self.assertTrue(qualify(self.runs[:2], "cpu"))
        self.assertTrue(qualify(self.runs, "kleidiai"))
        self.edit(2, results=self.edit(2)["results"][:1])
        self.assertTrue(qualify(self.runs, "cpu"))

    def test_duplicate_collection(self):
        uid = str(uuid4())
        for i, run in enumerate(self.runs):
            self.write(run, uid)
            self.edit(i, savedAtMs=i)
        self.assertTrue(qualify(self.runs, "cpu"))

    def test_speech_failure(self):
        for i, run in enumerate(self.runs):
            with self.assertRaises(SystemExit) as error:
                self.write(run, str(uuid4()), True, 8 if i else None)
            self.assertEqual(error.exception.code, 2)
            self.edit(i, savedAtMs=i)
        self.assertTrue(qualify(self.runs, "cpu"))
        for i in range(3):
            gate = self.edit(i)["gate"]
            self.assertFalse(gate["passed"])
            self.assertTrue(gate["failures"])
            gate.update(passed=True, failures=[])
            self.edit(i, gate=gate)
        self.assertTrue(qualify(self.runs, "cpu"))

    def test_speech_mode_and_mixed_profiles(self):
        self.assertTrue(qualify(self.runs, "cpu", require_speech=True))
        for i, run in enumerate(self.runs):
            self.write(run, str(uuid4()), True)
            if i < 2:
                self.assertTrue(qualify(self.runs, "cpu"))
        self.assertEqual(qualify(self.runs, "cpu", require_speech=True), [])
        self.write(self.runs[1], str(uuid4()), True, extra=("--gate-max-wer", "0.01"))
        self.assertTrue(qualify(self.runs, "cpu"))

    def test_missing_or_failed_evidence(self):
        snapshot = self.edit(0)
        for fields in (dict(runId=None), dict(runId="bad"), dict(runId=str(uuid4())),
                       dict(gate=None), dict(schemaVersion=1)):
            with self.subTest(fields=fields):
                self.edit(0, **{**snapshot, **fields})
                self.assertTrue(qualify(self.runs, "cpu"))
        for fields in (dict(enabled=False), dict(version=99), dict(passed=False), dict(options={})):
            with self.subTest(fields=fields):
                self.edit(0, **{**snapshot, "gate": {**snapshot["gate"], **fields}})
                self.assertTrue(qualify(self.runs, "cpu"))

    def test_recheck_custom_and_mandatory_limits(self):
        for run in self.runs:
            self.write(run, str(uuid4()), extra=("--gate-max-wer", "0.01", "--gate-max-der", "0.5"))
        self.assertEqual(qualify(self.runs, "cpu"), [])
        rows = self.edit(0)["results"]
        rows[0].update(wer=0.02, der=0.04)
        self.edit(0, results=rows)
        errors = " ".join(qualify(self.runs, "cpu"))
        self.assertIn("WER", errors)
        self.assertIn("DER", errors)

    def test_collect_checks_device_marker_and_preserves_identity(self):
        run = self.runs[0]
        uid = str(uuid4())
        self.write(run, uid, True)
        marker = dict(runId=uid, variants=["q4_k_m"], manual=False, speech=True)
        device = Mock()
        device.fetch.side_effect = lambda remote, path: path.write_bytes((run / path.name).read_bytes())
        device.shell.return_value = json.dumps(marker)
        args = argparse.Namespace(reports=run / "collected", fixtures=run, backend="cpu")
        collect(device, args)
        result = json.loads((args.reports / "q4_k_m/result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["runId"], uid)
        self.assertTrue(result["gate"]["options"]["gate_require_speech"])
        args.reports = run / "changed"
        device.shell.side_effect = [json.dumps(marker), json.dumps(dict(marker, runId=str(uuid4())))]
        with self.assertRaisesRegex(ValueError, "changed during collection"):
            collect(device, args)
        args.reports = run / "stale"
        device.shell.side_effect = None
        path = run / (Path(DIALOG).stem + ".metrics.json")
        path.write_text(json.dumps(dict(json.loads(path.read_text()), runId=str(uuid4()))))
        with self.assertRaisesRegex(ValueError, "metrics do not match"):
            collect(device, args)
