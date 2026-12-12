"""Check an uninterrupted external-PCM test. Does not measure physical playback."""
import argparse
import json
from pathlib import Path

FIELDS = {"elapsedMs", "inputFrames", "audioFrames", "translationUpdates", "signalPackets",
          "translated", "voiced", "missing", "unmatched", "translationGapMs", "signalGapMs",
          "maxFeedLagMs", "rssKiB", "cpuMs"}
COUNTERS = FIELDS - {"missing", "unmatched", "rssKiB"}


def score(rows, seconds=1800, max_gap=60):
    if min(seconds, max_gap) <= 0:
        raise ValueError("Expected positive durations")
    if len(rows) < 3:
        raise ValueError("Incomplete report")
    phases = ["start"] + ["feed"] * (len(rows) - 3) + ["drain", "done"]
    for i, (row, phase) in enumerate(zip(rows, phases)):
        if (not isinstance(row, dict) or set(row) != FIELDS | {"phase"} or row["phase"] != phase or
                any(type(row[k]) is not int or row[k] < 0 for k in FIELDS)):
            raise ValueError(f"Unexpected record at line {i+1}")
        if (row["missing"] > row["translated"] or row["unmatched"] > row["voiced"] or
                row["translated"] - row["missing"] != row["voiced"] - row["unmatched"] or
                row["translated"] > row["translationUpdates"] or
                row["voiced"] > row["signalPackets"] or row["signalPackets"] > row["audioFrames"]):
            raise ValueError(f"Inconsistent delivery counts at line {i+1}")
        if i and any(row[k] < rows[i-1][k] for k in COUNTERS):
            raise ValueError(f"Counter reset at line {i+1}")
        if phase == "feed" and not 160000 * i <= row["inputFrames"] < 160000 * i + 320:
            raise ValueError("Missing or repeated ten-second sample")
        if row["elapsedMs"] * 16 + 16 < row["inputFrames"]:
            raise ValueError("Input is faster than real time")
    start, drain, done = rows[0], rows[-2], rows[-1]
    if any(start[k] for k in ("inputFrames", "audioFrames", "translationUpdates", "signalPackets")):
        raise ValueError("Test did not start from an empty session")
    if done["inputFrames"] != drain["inputFrames"] or len(rows) - 3 != drain["inputFrames"] // 160000:
        raise ValueError("Incomplete input timeline")
    failures = []
    if drain["inputFrames"] < seconds * 16000 or drain["elapsedMs"] - start["elapsedMs"] < seconds * 1000 - 1:
        failures.append("shortRun")
    if not done["translated"] or not done["voiced"]:
        failures.append("noOutput")
    if done["missing"] or done["unmatched"]:
        failures.append("cardMismatch")
    for k in ("translationGapMs", "signalGapMs"):
        if done[k] > max_gap * 1000:
            failures.append(k)
    rss = [r["rssKiB"] for r in rows[:-1] if r["rssKiB"]]
    return dict(passed=not failures, failures=failures, requestedSeconds=seconds, gapLimitSeconds=max_gap,
                feedMs=drain["elapsedMs"] - start["elapsedMs"], inputFrames=drain["inputFrames"],
                drainAndDestroyMs=done["elapsedMs"] - drain["elapsedMs"],
                maxFeedLagMs=done["maxFeedLagMs"], cpuMs=done["cpuMs"] - start["cpuMs"],
                sampledPeakRssKiB=max(rss, default=None), readyRssKiB=start["rssKiB"] or None,
                beforeDrainRssKiB=drain["rssKiB"] or None, afterDestroyRssKiB=done["rssKiB"] or None,
                **{k: done[k] for k in ("translationUpdates", "signalPackets", "audioFrames", "translated",
                                         "voiced", "missing", "unmatched", "translationGapMs", "signalGapMs")})


def score_file(path, seconds=1800, max_gap=60):
    return score([json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()], seconds, max_gap)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--max-gap", type=int, default=60, help="Flag a translation or signal gap longer than N seconds")
    options = parser.parse_args()
    try:
        result = score_file(options.report, options.seconds, options.max_gap)
    except (ValueError, OSError) as error:
        parser.error(f"Unscorable: {error}")
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
