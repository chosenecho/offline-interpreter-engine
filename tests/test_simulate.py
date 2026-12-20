"""Exercise the scoring contract independently of ASR model availability."""
from pathlib import Path
import sys
import tempfile
import unittest
import wave
from types import SimpleNamespace
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from simulate import audio, score, sentences


class SimulationTest(unittest.TestCase):
    ref = [dict(text="One two", speaker="A", start_ms=0, end_ms=20),
           dict(text="Three four", speaker="B", start_ms=40, end_ms=60)]

    def test_clusters_are_unordered_and_gaps_are_scored(self):
        got = [dict(text="One two", speaker="Y", done_ms=120),
               dict(text="Three four", speaker="X", done_ms=260)]
        s = score(self.ref, got)
        self.assertEqual((s["speakerErrorPositions"], s["p90Ms"]), ([], 200))
        got[0]["text"] += " Three"
        got[1]["text"] = "four"
        s = score(self.ref, got)
        self.assertEqual((s["mergedAt"], s["splitAt"], s["speakerErrorPositions"]), ([2], [3], [3]))
        self.assertEqual(s["latencySamples"], 2)

    def test_optional_boundary_keeps_mid_sentence_failure(self):
        got = [dict(text=x, speaker="Y", done_ms=20) for x in ("One", "two", "three")]
        s = score([dict(text="One. Two three", speaker="A", end_ms=10, optionalCuts=[1])], got)
        self.assertEqual((s["optionalSplits"], s["splitAt"]), ([1], [2]))

    def test_edit_counts_and_empty_output(self):
        self.assertEqual(score(self.ref, [])["deletions"], 4)
        s = score([dict(text="你好。", speaker="A", end_ms=10)],
                  [dict(text="你早", speaker="B", done_ms=20)])
        self.assertEqual((s["unit"], s["errorRate"], s["latencySamples"]), ("CER", .5, 0))

    def test_wav_and_deterministic_noise(self):
        with tempfile.TemporaryDirectory() as folder:
            wav, ref = Path(folder)/"test.wav", Path(folder)/"ref.json"
            with wave.open(str(wav), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", ""))
                f.writeframes(b"\x10\x01"*960)
            ref.write_text(json.dumps(dict(durationMs=60, sentences=self.ref)))
            args = SimpleNamespace(pause=30, speed=2, gain=.9, noise=15, seed=1)
            data, labels = audio(wav, ref, args)
            self.assertEqual((len(data), labels[1]["start_ms"]), (50*32, 40))
            self.assertEqual(audio(wav, ref, args)[0], data)
            with self.assertRaises(ValueError):
                audio(wav, None, args)

    def test_upsert_and_snapshot_do_not_duplicate(self):
        row = dict(idx=0, source="hello", translation="你好", state="done", speakerId="A")
        card = dict(id=1, sentences=[row])
        data = "12\tsubtitleUpsert\t" + json.dumps(dict(card=card))
        data += "\n24\tsubtitles\t" + json.dumps([card])
        self.assertEqual([s["done_ms"] for s in sentences(data.encode())], [12])
