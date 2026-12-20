from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from isolate import replay
from scoring import score

ROOT = Path(__file__).resolve().parents[2]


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
        missing = metrics(dict(BASE["turns"][0], translation=""), BASE["turns"][1])
        self.assertEqual(score(REF, missing)["completionDelaysMs"], [None, 100])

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
