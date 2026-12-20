"""Sweep a quality threshold on cached sentence probes, without re-running models."""
import argparse
from pathlib import Path
import subprocess

import json
from hashlib import sha256


def replay(metrics, binary, thresholds):
    if not thresholds or min(thresholds) < 0:
        raise ValueError("Expected nonnegative quality thresholds in samples")
    rows, requests = [], []
    for index, event in enumerate(metrics["labTrace"]):
        if event["event"] != "sentence":
            continue
        before, candidate = event["beforeSpeaker"], event["candidateSpeaker"]
        samples = event["cleanSamples"]
        for threshold in thresholds:
            row = dict(eventIndex=index, recordId=event["recordId"], thresholdSamples=threshold,
                       originalReason=event["reason"], split=None)
            rows.append(row)
            if not before or samples is None or event["reason"] in ("no_embedding", "no_split_check"):
                row["skip"] = "no_split_input"
            elif event["bestSim"] is None and samples >= threshold:
                row["skip"] = "missing_classifier_probe"
            else:
                relation = 0 if not candidate else 1 if candidate == before else 2
                values = (relation, event["bestSim"] or 0, event["margin"] or 0,
                          event["clusterCount"] or 0, samples, int(samples < threshold),
                          event.get("overlapRatio", 1.0))  # Legacy traces excluded short matches.
                requests.append(" ".join(map(str, values)))
    if not rows:
        raise ValueError("No cached sentence events")
    result = subprocess.run([str(binary.resolve())], input="\n".join(requests), text=True,
                            capture_output=True, check=True, timeout=30)
    output = result.stdout.splitlines()
    if len(output) != len(requests) or not set(output) <= {"0", "1"}:
        raise ValueError("Invalid speaker probe response")
    answers = iter(output)
    for row in rows:
        if "skip" not in row:
            row["split"] = next(answers) == "1"
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metrics", type=Path)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--threshold", type=int, nargs="+", default=[14400])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = replay(json.loads(args.metrics.read_text(encoding="utf8")), args.binary, args.threshold)
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(dict(metricsSha256=sha256(args.metrics.read_bytes()).hexdigest(),
                       binarySha256=sha256(args.binary.read_bytes()).hexdigest(), rows=rows), stream)
    raise SystemExit(0 if any("skip" not in row for row in rows) else 1)
