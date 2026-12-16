"""Submit the deployed suite, fetch results and verify recorded evidence locally."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "out/lab_suite"
PC = Path("C:/WorkSpace/pc/pc.py")
sys.path.insert(0, str(ROOT / "tools/lab"))
from isolate import replay
from suite import THRESHOLDS
from run import LIMITS, digest, read, regressions, score, simulate


def pc(*args):
    return subprocess.check_output([sys.executable, "-X", "utf8", PC, *args],
                                   cwd=OUT, encoding="utf8").strip()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_sweep(metrics, summary, rows):
    legacy = "thresholds" not in summary and not any("shadowProbe" in e for e in metrics["labTrace"])
    thresholds = [12800, 13600, 14400, 16000] if legacy else THRESHOLDS
    require(legacy or summary.get("thresholds") == thresholds, "Unexpected isolation thresholds")
    with tempfile.TemporaryDirectory() as temp:
        probe = Path(temp)/"speaker_probe.exe"
        subprocess.run(["g++", "-std=c++17", "-I", ROOT/"include", ROOT/"tools/lab/speaker_probe.cpp",
                        ROOT/"src/speaker_clusterer.cpp", "-o", probe], check=True, cwd=temp)
        expected = replay(metrics, probe, thresholds)
    # JSON comparison distinguishes false from 0 and true from 1.
    require(json.dumps(rows, sort_keys=True) == json.dumps(expected, sort_keys=True),
            "Isolation rows differ from local production predicate")
    print("Isolation verified", len(rows), "rows", thresholds)


def verify(folder, html=False):
    summary = read(folder/"summary.json")
    dialog = folder/"02_two_speaker_dialog"
    single = folder/"01_single_speaker_talk"
    required = ["base", "repeat", "fast-preset", "long", "burst", "fault",
                "transformed", "virtual", "backlog"]
    passed = True
    probes = set()
    for path, ids in [(dialog, required), (single, ["base"])]:
        report = read(path/"report.json")
        rows = report["runs"]
        require([row["id"] for row in rows] == ids, f"Incomplete {path.name}")
        for row in rows:
            name = row["id"]
            run = path/name
            metrics = read(run/"metrics.json")
            require(digest((run/"metrics.json").read_bytes()) == row["provenance"]["metricsSha256"]
                    and metrics == row["metrics"], f"Metrics mismatch {run}")
            require(digest((run/"input.pcm").read_bytes()) == row["pcmSha256"]
                    and read(run/"reference.json") == row["reference"], f"Input mismatch {run}")
            scores = score(row["reference"], metrics)
            require(scores == row["scores"], f"Score mismatch {run}")
            baseline = rows[-2]["scores"] if name == "backlog" else None
            expected = regressions(scores, LIMITS, baseline)
            if name in ("virtual", "backlog"):
                require(metrics == simulate(rows[0]["metrics"], row["params"]), f"Simulation mismatch {run}")
            else:
                require(row["mode"] == "cli" and metrics["labTrace"]
                        and "--tts" not in row["provenance"]["command"], f"Unexpected CLI {run}")
                probes.add(row["provenance"]["probeSha256"])
                code = row["provenance"]["exitCode"]
                if code:
                    expected.append(f"probe exit {code}")
            require(expected == row["regressions"], f"Gate mismatch {run}")
            print(path.name[:2], name, "speakerErrorWords", scores["speakerErrorWords"],
                  "P50/P95", scores["latencyP50Ms"], scores["latencyP95Ms"], row["regressions"])
            require(row["passed"] == (not row["regressions"]), f"Inconsistent gate {run}")
        require(report["passed"] == all(row["passed"] for row in rows), f"Gate mismatch {path}")
        passed &= report["passed"]
    require(len(probes) == 1, "Probe changed during suite")
    isolated = read(folder/"isolate.json")
    require(isolated["metricsSha256"] == digest((dialog/"base/metrics.json").read_bytes())
            and isolated["binarySha256"] == digest((folder/"speaker_probe").read_bytes())
            and any(row["split"] is not None for row in isolated["rows"]), "Isolation evidence missing")
    verify_sweep(read(dialog/"base/metrics.json"), summary, isolated["rows"])
    require(passed == summary["passed"], "Summary mismatch")
    if html:
        subprocess.run([sys.executable, "-B", ROOT/"tools/lab_ui/build.py",
                        dialog/"report.json", single/"report.json", "--out", folder/"index.html",
                        "--demo-pcm", dialog/"base/input.pcm", "--demo-pcm", single/"base/input.pcm"], check=True)
    print("Evidence verified. Quality gates:", "PASS" if passed else "FAIL")
    return int(not passed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--fetch", metavar="JOB", help="resume waiting for an existing job")
    options.add_argument("--verify", type=Path, help="offline verification of a fetched job directory")
    parser.add_argument("--html", action="store_true", help="bundle both reports and synthetic audio")
    args = parser.parse_args()
    if args.verify:
        return verify(args.verify, args.html)
    OUT.mkdir(parents=True, exist_ok=True)
    job = args.fetch or pc("run", "python3 -B /opt/interpreter-lab/current/tools/lab_suite/suite.py")
    require(re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{6}", job), f"Unexpected job ID {job}")
    print(job, flush=True)
    while (state := pc("state", job)) in ("queued", "running"):
        time.sleep(10)
    pc("fetch", job)
    folder = OUT/"results"/job
    print(folder, "exit", state)
    require(state in ("0", "1") and (folder/"summary.json").exists(), f"Job failed, see {folder/'log'}")
    result = verify(folder, args.html)
    require(result == int(state), "Job exit code mismatch")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
