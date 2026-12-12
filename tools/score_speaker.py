"""Score paired SDK callbacks for a synthetic A/B dialogue. This does not measure playback."""
import argparse
import json
import math
from pathlib import Path

from score_replay import normalize_words


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def align(ref, cards):
    """Map each reference word to its card, independent of predicted speaker labels."""
    sentences = ref["sentences"]
    if ref["sampleRate"] != 16000 or {s["speaker"] for s in sentences} != {"A", "B"}:
        raise ValueError("Expected 16 kHz labels for A (enrolled) and B")
    seen, transcript, owners = set(), [], []
    for card in cards:
        cid = card["id"]
        part = normalize_words(card["originalText"])
        if type(cid) is not int or cid <= 0 or cid in seen or not part:
            raise ValueError("Invalid or repeated subtitle card")
        seen.add(cid)
        transcript.extend(part)
        owners.extend([cid] * len(part))
    cursor = previous_end = 0
    for i, sentence in enumerate(sentences):
        if not previous_end <= sentence["start_ms"] < sentence["end_ms"] <= ref["durationMs"]:
            raise ValueError(f"Invalid timing at sentence {i}")
        previous_end = sentence["end_ms"]
        words = normalize_words(sentence["text"])
        if not words:
            raise ValueError(f"Missing words at sentence {i}")
        end = cursor + len(words)
        if transcript[cursor:end] != words:
            raise ValueError(f"Unaligned transcript at sentence {i}")
        shared = ((cursor > 0 and owners[cursor - 1] == owners[cursor]) or
                  (end < len(owners) and owners[end - 1] == owners[end]))
        yield sentence, list(dict.fromkeys(owners[cursor:end])), shared
        cursor = end
    if cursor != len(transcript):
        raise ValueError("Extra transcript words")


def score_run(ref, run, enabled):
    if (run["filter"] is not enabled or type(run["inputFrames"]) is not int or
            type(ref["durationMs"]) is not int or abs(run["inputFrames"] - 16 * ref["durationMs"]) > 16):
        raise ValueError("Wrong filter setting or dialogue duration")
    audio = {}
    for item in run["audio"]:
        cid, first, signal = item["id"], item["firstMs"], item["signalMs"]
        if (any(type(x) is not int for x in (cid, first, signal, item["frames"])) or
                cid in audio or item["frames"] < 1 or first < 0 or (signal != -1 and signal < first)):
            raise ValueError("Invalid callback data")
        audio[cid] = item
    rows = []
    matched = set()
    for sentence, ids, shared in align(ref, run["cards"]):
        if enabled and shared:
            raise ValueError("Cannot attribute a shared subtitle to one speaker with filtering on")
        expected = not enabled or sentence["speaker"] == "B"
        matched.update(ids)
        chunks = [audio[cid] for cid in ids if cid in audio]
        signals = [d["signalMs"] for d in chunks if d["signalMs"] >= 0]
        rows.append(dict(speaker=sentence["speaker"], expected=expected, ids=ids,
                         delivered=len(signals), audio=chunks,
                         endMs=sentence["end_ms"], shared=shared,
                         firstSignalDeltaMs=min(signals) - sentence["end_ms"] if signals and not shared else None))
    if audio.keys() - matched:
        raise ValueError("Audio without matching subtitle IDs")
    return rows


def summarize(runs):
    rows = [row for run in runs for row in run]
    expected = [r for r in rows if r["expected"]]
    suppressed = [r for r in rows if not r["expected"]]
    missing = sum(r["delivered"] == 0 for r in expected)
    partial = sum(0 < r["delivered"] < len(r["ids"]) for r in expected)
    unexpected = sum(bool(r["audio"]) for r in suppressed)
    # Split cards may start before sentence end. Keep signed offsets and report these separately.
    offsets = sorted(r["firstSignalDeltaMs"] for r in expected if r["firstSignalDeltaMs"] is not None)

    def percentile(p):
        return offsets[math.ceil(len(offsets) * p / 100) - 1] if offsets else None

    return dict(passed=not (missing or partial or unexpected), runs=runs,
                expected=len(expected), missing=missing, partial=partial, suppressed=len(suppressed),
                sharedSentences=sum(r["shared"] for r in rows),
                withUnexpectedPCM=unexpected, withUnexpectedSignal=sum(r["delivered"] > 0 for r in suppressed),
                firstSignalDeltaMs=dict(n=len(offsets), negative=sum(x < 0 for x in offsets),
                                        p50=percentile(50), p95=percentile(95)))


def score_pairs(ref, pairs):
    if not pairs:
        raise ValueError("Expected at least one off/on pair")
    result = {}
    for i, mode in enumerate(("off", "on")):
        result[mode] = summarize([score_run(ref, pair[i], bool(i)) for pair in pairs])
    result["passed"] = result["on"]["passed"] and result["off"]["passed"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--pair", nargs=2, type=Path, metavar=("OFF", "ON"), action="append", required=True)
    args = parser.parse_args()
    try:
        report = score_pairs(read(args.reference), [(read(a), read(b)) for a, b in args.pair])
    except (ValueError, KeyError, TypeError, OSError) as e:
        parser.error(f"Unscorable: {e}")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["passed"] else 1)
