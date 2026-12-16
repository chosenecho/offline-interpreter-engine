import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from isolate import replay
from run import execute, parameters, ROOT, write
from scoring import score, regressions
from simulation import simulate, transform

REF = {"durationMs": 200, "sentences": [
    dict(startMs=0, endMs=80, text="One two", speaker="A"),
    dict(startMs=80, endMs=200, text="Three four five", speaker="B"),
]}


def turn(text, speaker, start, end):
    return dict(source=text, speakerId=speaker, audioStartMs=start, audioEndMs=end,
                translation="译", translationDoneRelMs=end+100, asrCommittedRelMs=end+20,
                asrMs=10, speakerMs=10, translateMs=80, segmentId=1, recordId=end)


def metrics(*turns):
    return dict(schemaVersion=2, turnCount=len(turns), audioDurationMs=200, turns=list(turns))


BASE = metrics(turn("One two", "Y", 0, 80), turn("Three four five", "X", 80, 200))
PCM = b"\x02\x00" * 3200


class LabTests(unittest.TestCase):
    def test_speaker_mapping(self):
        self.assertEqual(score(REF, BASE)["speakerErrors"], 0)
        bad = metrics(turn("One two Three", "Y", 0, 100), turn("four five", "X", 100, 200))
        s = score(REF, bad)
        self.assertEqual(s["wer"], 0)
        self.assertEqual(s["speakerErrorWords"], [3])
        self.assertEqual(s["observedChanges"], [3])
        self.assertEqual(s["completionDelaysMs"], [120, 100])

    def test_edits_and_missing_translation(self):
        bad = metrics(turn("One hi", "", 0, 80))
        s = score(REF, bad)
        self.assertEqual(s["missingSentenceIds"], [2])
        self.assertEqual(s["speakerErrorWords"], [1])
        self.assertEqual(s["deletions"], 3)
        self.assertEqual(s["substitutions"], 1)
        self.assertIsNone(s["latencyP95Ms"])
        self.assertTrue(regressions(s, {}, score(REF, BASE)))
        missing = metrics(dict(BASE["turns"][0], translation=""), BASE["turns"][1])
        self.assertEqual(score(REF, missing)["completionDelaysMs"], [None, 100])

    def test_reference_mapping_and_packet_loss(self):
        p = parameters("prepare", dict(speed=2, pauseMs=50, shiftMs=20))
        data, ref = transform(PCM, REF, p)
        self.assertEqual(len(data), 170*32)
        self.assertEqual(ref["sentences"][0]["endMs"], 60)
        self.assertEqual(ref["sentences"][1]["startMs"], 110)
        self.assertFalse(any(data[60*32:110*32]))
        p = parameters("prepare", dict(noise=20, dropEvery=2))
        data, _ = transform(PCM, REF, p)
        self.assertEqual(data, transform(PCM, REF, p)[0])
        self.assertFalse(any(data[1280:2560]))

    def test_virtual_queue(self):
        p = parameters("simulate", dict(mtMs=400, jitterMs=30, tts=True, ttsMs=100))
        result = simulate(BASE, p)
        self.assertGreater(result["wallElapsedMs"], 1000)
        self.assertEqual(result["labTrace"][1]["wallMs"], 70)
        self.assertGreater(max(e.get("waitMs", 0) for e in result["labTrace"]), 0)
        self.assertEqual(BASE["turns"][0]["translateMs"], 80)

    def test_plan(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            write(base/"ref", REF)
            write(base/"raw", BASE)
            (base/"pcm").write_bytes(PCM)
            write(base/"plan", dict(reference="ref", pcm="pcm", runs=[
                dict(id="a", mode="import", metrics="raw"),
                {"id": "b", "from": "a", "mode": "simulate", "baseline": "a",
                 "grid": {"mtMs": [0, 500]}},
            ]))
            report = execute(base/"plan", base/"out")
            self.assertFalse(report["passed"])
            self.assertEqual(len(report["runs"]), 3)
            self.assertTrue(report["runs"][0]["passed"])
            self.assertEqual((base/"out/a/metrics.json").read_bytes(), (base/"raw").read_bytes())
            self.assertIn("latencyP95Ms", str(report["runs"][2]["regressions"]))
            with self.assertRaises(FileExistsError):
                execute(base/"plan", base/"out")

    def test_invalid_parameters(self):
        for p in (dict(typo=True), dict(speed=0), dict(jitterMs=40),
                  dict(mtMs=5001), dict(fast=True, jitterMs=1)):
            with self.assertRaises(ValueError):
                parameters("cli", p)

    @unittest.skipUnless(shutil.which("g++"), "g++ required for production predicate")
    def test_production_predicate(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d)/"speaker_probe.exe"
            subprocess.run(["g++", "-std=c++17", "-Iinclude", "tools/lab/speaker_probe.cpp",
                            "src/speaker_clusterer.cpp", "-o", str(binary)], check=True, cwd=ROOT)
            e = dict(event="sentence", beforeSpeaker="A", candidateSpeaker="B", recordId=1,
                     cleanSamples=14400, bestSim=.7, margin=.2, clusterCount=2, reason="split")
            trace = [e, dict(e, cleanSamples=12000, bestSim=None, reason="low_quality")]
            rows = replay(dict(labTrace=trace), binary, [14400, 16000, 11000])
            self.assertEqual([r["split"] for r in rows], [True, False, True, False, False, None])
            self.assertEqual(rows[-1]["skip"], "missing_classifier_probe")
