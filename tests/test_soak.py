import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from device_replay import run_replay
from score_soak import score


def fixture():
    start = dict(phase="start", elapsedMs=0, inputFrames=0, audioFrames=0, translated=0, voiced=0,
                 translationUpdates=0, signalPackets=0, missing=0, unmatched=0, translationGapMs=0,
                 signalGapMs=0, maxFeedLagMs=0, rssKiB=100, cpuMs=10)
    feed = dict(start, phase="feed", elapsedMs=10000, inputFrames=160000, translationUpdates=2,
                translated=1, missing=1, translationGapMs=7000, signalGapMs=10000, rssKiB=200, cpuMs=250)
    drain = dict(feed, phase="drain", elapsedMs=12000, inputFrames=192000, audioFrames=1000, voiced=1,
                 signalPackets=2, missing=0, rssKiB=190, cpuMs=280)
    done = dict(drain, phase="done", elapsedMs=12800, cpuMs=340, rssKiB=20)
    return [start, feed, drain, done]


class SoakTest(unittest.TestCase):
    def test_short_run_is_not_acceptance(self):
        rows = fixture()
        result = score(rows, seconds=12)
        self.assertTrue(result["passed"])
        self.assertEqual(result["sampledPeakRssKiB"], 200)
        self.assertEqual(result["beforeDrainRssKiB"], 190)
        self.assertEqual(result["afterDestroyRssKiB"], 20)
        self.assertEqual(result["cpuMs"], 330)
        self.assertEqual(result["drainAndDestroyMs"], 800)
        self.assertEqual(score(rows)["failures"], ["shortRun"])
        self.assertEqual(score(rows, seconds=12, max_gap=8)["failures"], ["signalGapMs"])
        rows[-1].update(missing=1, unmatched=1)
        self.assertEqual(score(rows, seconds=12)["failures"], ["cardMismatch"])

    def test_reject_incomplete_and_inconsistent_timelines(self):
        rows = fixture()
        for bad in (rows[:-1], rows[1:], rows[:1] + rows[2:], rows + rows, [],
                    rows[:-1] + [dict(rows[-1], inputFrames=193000)],
                    rows[:-1] + [dict(rows[-1], missing=1)],
                    rows[:-1] + [dict(rows[-1], signalPackets=1)],
                    rows[:-1] + [dict(rows[-1], rssKiB=-1)],
                    rows[:-1] + [dict(rows[-1], cpuMs=True)],
                    rows[:1] + [dict(rows[1], elapsedMs=7000)] + rows[2:]):
            with self.subTest(rows=bad), self.assertRaises(ValueError):
                score(bad)

    def test_no_output_and_unavailable_rss(self):
        rows = fixture()
        for row in rows:
            row.update(audioFrames=0, voiced=0, translated=0, missing=0, translationUpdates=0,
                       signalPackets=0, rssKiB=0)
        result = score(rows, seconds=12)
        self.assertIsNone(result["sampledPeakRssKiB"])
        self.assertEqual(result["failures"], ["noOutput"])

    def test_remote_run_and_failure_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("libonnxruntime.so", "libc++_shared.so", "test_replay_sdk"):
                (root / name).write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0")
            (root / "input.pcm").write_bytes(bytes(320000))
            for platform in ("android", "ohos"):
                for failure in (False, True):
                    out = root / (platform + str(failure))
                    args = argparse.Namespace(platform=platform, serial="test", tool=None, directory=root,
                        runtime=root / "libonnxruntime.so", abi="arm64-v8a", models=root,
                        reports=out, input=[root / "input.pcm"], target="zh", tts=False,
                        soak=12, max_gap=60, repeat=1, timeout=20)

                    def execute(cmd, **kwargs):
                        if "pull" in cmd or "recv" in cmd:
                            Path(cmd[-1]).write_text("\n".join(map(json.dumps, fixture())))
                        if "--soak 12" in str(cmd[-1]):
                            self.assertGreater(kwargs["timeout"], 42)
                            if failure:
                                raise subprocess.TimeoutExpired("shell", 44)
                        return argparse.Namespace(stdout=b"OI_EXIT=0\n")

                    with patch("device_replay.check", return_value=[]) as check, patch(
                            "device_replay.subprocess.run", side_effect=execute) as run:
                        if failure:
                            with self.assertRaises(subprocess.TimeoutExpired):
                                run_replay(args)
                            self.assertTrue((out / "run-1/partial.jsonl").is_file())
                            self.assertFalse((out / "run-1/summary.json").exists())
                        else:
                            run_replay(args)
                            self.assertTrue(json.loads((out / "run-1/summary.json").read_text())["passed"])
                        self.assertTrue(check.call_args.args[-1])
                        self.assertIn("rm -rf /data/local/tmp/oi-replay-", run.call_args.args[0][-1])
