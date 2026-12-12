import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from device_replay import run_replay
from score_speaker import score_pairs


def delivery(cid, ms):
    return dict(id=cid, firstMs=90, signalMs=ms, frames=640)


class SpeakerTest(unittest.TestCase):
    def setUp(self):
        self.ref = dict(sampleRate=16000, durationMs=6000, fileName="dialog.pcm", sentences=[
            dict(speaker="A", text="Hello!", start_ms=0, end_ms=1000),
            dict(speaker="B", text="Good morning", start_ms=1050, end_ms=5500)])
        # Intentionally wrong roles. Ground truth must be independent of predictions.
        cards = [dict(id=i, role="SELF", originalText=t)
                 for i, t in enumerate(["hello", "good", "morning."], 1)]
        self.off = dict(filter=False, inputFrames=96000, cards=cards, audio=[
            delivery(1, 1150), delivery(2, 5000), delivery(3, 6000)])
        self.on = dict(filter=True, inputFrames=96000, cards=cards, audio=self.off["audio"][1:])

    def score(self):
        return score_pairs(self.ref, [(self.off, self.on)])

    def test_offsets_and_counts(self):
        result = self.score()
        self.assertTrue(result["passed"])
        self.assertEqual(result["on"]["suppressed"], 1)
        self.assertEqual(result["on"]["expected"], 1)
        self.assertEqual(result["off"]["firstSignalDeltaMs"],
                         dict(n=2, negative=1, p50=-500, p95=150))

    def test_partial_missing_self_and_silence(self):
        self.on["audio"].pop()
        self.on["audio"].append(delivery(1, 1800))
        result = self.score()
        self.assertFalse(result["passed"])
        self.assertEqual(result["on"]["withUnexpectedSignal"], 1)
        self.assertEqual(result["on"]["partial"], 1)
        self.on["audio"] = [delivery(1, -1), delivery(2, -1)]
        result = self.score()["on"]
        self.assertEqual(result["missing"], 1)
        self.assertEqual(result["withUnexpectedPCM"], 1)
        self.assertEqual(result["withUnexpectedSignal"], 0)
        self.assertIsNone(result["firstSignalDeltaMs"]["p95"])

    def test_shared_cards_have_no_sentence_onset(self):
        self.off["cards"] = [dict(id=1, originalText="Hello Good morning")]
        self.off["audio"] = [delivery(1, 2000)]
        result = self.score()["off"]
        self.assertEqual(result["sharedSentences"], 2)
        self.assertEqual(result["firstSignalDeltaMs"]["n"], 0)
        self.on["cards"] = self.off["cards"]
        with self.assertRaisesRegex(ValueError, "shared"):
            self.score()

    def test_invalid_reports_cannot_pass(self):
        for changes in [dict(filter=False), dict(inputFrames=123),
                        dict(audio=self.on["audio"] + [delivery(7, 2000)]),
                        dict(audio=[delivery(2, 200), delivery(2, 300)]),
                        dict(cards=self.on["cards"][:-1]),
                        dict(cards=[dict(id=1, originalText="news")] + self.on["cards"]),
                        dict(cards=[dict(id=1, originalText="Hello")] * 3)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                score_pairs(self.ref, [(self.off, {**self.on, **changes})])

    def test_device_pairs(self):
        def execute(cmd, **kwargs):
            if "pull" in cmd or "recv" in cmd:
                report = self.on if cmd[-2].endswith("-on.json") else self.off
                Path(cmd[-1]).write_text(json.dumps(report))
            return argparse.Namespace(stdout=b"OI_EXIT=0\n")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("libonnxruntime.so", "libc++_shared.so", "test_replay_sdk"):
                (root / name).write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0")
            (root / "dialog.ref.json").write_text(json.dumps(self.ref))
            (root / "dialog.pcm").write_bytes(bytes(192000))
            (root / "a.pcm").write_bytes(bytes(160000))
            for platform in ("android", "ohos"):
                args = argparse.Namespace(platform=platform, serial="test", tool=None,
                    directory=root, runtime=root / "libonnxruntime.so", abi="arm64-v8a", models=root,
                    reports=root / platform, input=[root / "a.pcm", root / "dialog.pcm"], target="zh",
                    tts=False, speaker=True, repeat=2, timeout=30)
                with patch("device_replay.check", return_value=[]) as check, patch(
                        "device_replay.subprocess.run", side_effect=execute) as run:
                    run_replay(args)
                    self.assertTrue(check.call_args.args[-1])
                    self.assertEqual(json.loads((args.reports / "speaker.json").read_text())["on"]["expected"], 2)
                    commands = [str(c.args[0][-1]) for c in run.call_args_list]
                    self.assertEqual(sum("./test_replay_sdk models dialog.pcm --speaker a.pcm " in c
                                         for c in commands), 4)
                    self.assertIn("rm -rf /data/local/tmp/oi-replay-", commands[-1])
