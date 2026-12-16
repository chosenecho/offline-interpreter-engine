import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from calibrate import delta, device_rows, measure, sha, traced_rows


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "base"
        self.folder.mkdir()
        self.ref = dict(durationMs=500, sentences=[
            dict(speaker="A", text="we win", startMs=0, endMs=200),
            dict(speaker="B", text="yes", startMs=250, endMs=480)])
        self.m = dict(schemaVersion=2, fileName="base.pcm", targetLang="zh", turnCount=1,
                      speakerCount=1, promptLeakCount=0, audioDurationMs=500,
                      turns=[dict(source="we win yes", speakerId="P", translation="OK",
                                  asrCommittedRelMs=410, translationDoneRelMs=530)])

    def test_speaker_delay(self):
        result = measure(self.m, self.ref, "base.pcm")
        self.assertEqual(result["speakerErrorWords"], [3])
        self.assertEqual(result["completionDelaysMs"], [330, 50])
        self.m["turns"][0]["source"] = "we win"
        partial = measure(self.m, self.ref, "base.pcm")
        self.assertEqual(delta(partial, result)["completionDelaysMs"], [0, None])

    def test_historical_identity(self):
        def rows():
            return list(device_rows(self.root, "talk", "digest", self.ref))
        req = dict(syntheticSample="talk", pcmSha256="digest", requestedVadPreset="FAST",
                   enableTts=False, targetLang="zh", hapSha256="source")
        (self.folder / "request.json").write_text(json.dumps(req))
        (self.folder / "summary.json").write_text(json.dumps(dict(files=[self.m])))
        (self.folder / "metrics.json").write_text(json.dumps(self.m))
        self.assertEqual(rows()[0]["preset"], "FAST")
        self.m["fileName"] = "unrelated.pcm"
        (self.folder / "metrics.json").write_text(json.dumps(self.m))
        with self.assertRaisesRegex(ValueError, "summary"):
            rows()
        with self.assertRaisesRegex(ValueError, "PCM"):
            list(device_rows(self.root, "talk", "other", self.ref))

    def test_suite_integrity(self):
        labels = self.root / "labels"
        labels.write_text(json.dumps(self.ref))
        pcm = self.folder / "input.pcm"
        pcm.write_bytes(bytes(16000))
        digest = sha(pcm)
        metrics = self.folder / "metrics.json"
        metrics.write_text(json.dumps(dict(self.m, fileName="input.pcm", labTrace=[1])))
        params = dict(asrMs=0, mtMs=0, ttsMs=0, jitterMs=0, fast=False, preset="BALANCED", tts=False)
        row = dict(id="base", mode="cli", params=params, reference=self.ref, pcmSha256=digest,
                   provenance=dict(exitCode=0, metricsSha256=sha(metrics), probeSha256="probe"))
        report = dict(referenceSha256=sha(labels), pcmSha256=digest,
                      runs=[row, dict(row, mode="simulate"), dict(row, params=dict(params, fast=True))])
        (self.root / "report.json").write_text(json.dumps(report))
        self.assertEqual(len(list(traced_rows(self.root, self.ref, digest, labels))), 1)
        metrics.write_text("{}")
        with self.assertRaisesRegex(ValueError, "provenance"):
            list(traced_rows(self.root, self.ref, digest, labels))


if __name__ == "__main__":
    unittest.main()
