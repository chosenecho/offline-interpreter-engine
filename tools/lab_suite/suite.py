"""Run synthetic file-only CPU regressions from the deployed pc job directory."""
import os
from pathlib import Path
import subprocess
import sys

LAB = Path(__file__).resolve().parents[1] / "lab"
ROOT = LAB.parents[1]
WORKER = ROOT.parent
sys.path.insert(0, str(LAB))
from run import execute, write

THRESHOLDS = [12000, 12480, 12800, 13600, 14400, 16000]


def cli(name, **params):
    return dict(id=name, mode="cli", params=params)


def run_fixture(name, runs):
    print(name, flush=True)
    path = Path(name + ".json")
    fixture = WORKER / "fixtures" / name
    write(path, dict(pcm=str(fixture)+".pcm", reference=str(fixture)+".ref.json",
                     models=str(WORKER/"models"), probe=str(WORKER/"build-current/interpreter_probe"),
                     runs=runs))
    report = execute(path, Path(name))
    for row in report["runs"]:
        print(row["id"], row["regressions"], flush=True)
    return report


def main():
    os.environ["LD_LIBRARY_PATH"] = str(WORKER/"runtime")
    dialog = "02_two_speaker_dialog"
    talk = "01_single_speaker_talk"
    report = run_fixture(dialog, [
        cli("base"), cli("repeat"), cli("fast-preset", preset="FAST"),
        cli("long", preset="LONG"), cli("burst", fast=True),
        cli("fault", jitterMs=15, dropEvery=100, asrMs=100, mtMs=350),
        cli("transformed", speed=1.05, pauseMs=200, shiftMs=80, gain=.9, noise=50, fast=True),
        dict(id="virtual", mode="simulate", **{"from": "base"}),
        dict(id="backlog", mode="simulate", baseline="virtual", params=dict(mtMs=3000),
             **{"from": "base"}),
    ])
    binary = Path("speaker_probe")
    subprocess.run(["g++", "-std=c++17", "-I", ROOT/"include", LAB/"speaker_probe.cpp",
                    ROOT/"src/speaker_clusterer.cpp", "-o", binary], check=True)
    subprocess.run([sys.executable, "-B", LAB/"isolate.py", Path(dialog)/"base/metrics.json",
                    "--binary", binary, "--threshold", *map(str, THRESHOLDS),
                    "--out", "isolate.json"], check=True)
    single = run_fixture(talk, [cli("base")])
    passed = report["passed"] and single["passed"]
    write(Path("summary.json"), dict(passed=passed, snapshot=ROOT.name,
                                     reports=[dialog+"/report.json", talk+"/report.json"],
                                     isolate="isolate.json", thresholds=THRESHOLDS))
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
