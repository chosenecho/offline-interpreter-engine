"""Run a local experiment plan. Only execute plans and binaries you trust."""
import argparse
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess

from scoring import regressions, score
from simulation import normalize, simulate, transform

ROOT = Path(__file__).resolve().parents[2]
AUDIO = dict(speed=1., pauseMs=0, shiftMs=0, gain=1., noise=0, seed=1, dropEvery=0)
TIMING = dict(asrMs=0, mtMs=0, ttsMs=0, jitterMs=0, tts=False)
CLI = dict(fast=False, target="zh", preset="BALANCED")
DEFAULTS = {**AUDIO, **TIMING, **CLI}
LIMITS = dict(wer=0, incompleteSentences=0, speakerErrors=0, promptLeaks=0)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")


def version():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)
    try:
        return dict(revision=git("rev-parse", "HEAD").decode().strip(),
                    diffSha256=digest(git("diff", "HEAD", "--binary")))
    except (OSError, subprocess.CalledProcessError):
        return dict(revision=None)


def parameters(mode, supplied):
    allowed = {"cli": DEFAULTS, "import": {}, "simulate": TIMING, "prepare": AUDIO}[mode]
    extra = supplied.keys() - allowed.keys()
    if extra:
        raise ValueError(f"Unsupported {mode} parameters {extra}")
    p = {**allowed, **supplied}
    for key, value in p.items():
        if key in ("speed", "gain"):
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(key)
        elif type(value) != type(DEFAULTS[key]) or (type(value) is int and value < 0):
            raise ValueError(key)
    if mode == "cli" and (p["preset"] not in ("FAST", "BALANCED", "LONG")
                          or max(p["asrMs"], p["mtMs"], p["ttsMs"]) > 5000):
        raise ValueError("Invalid CLI preset or delay")
    if (not .25 <= p.get("speed", 1) <= 4 or p.get("target", "zh") not in ("zh", "en")
            or p.get("jitterMs", 0) > 39 or (p.get("fast") and p["jitterMs"])
            or (p.get("ttsMs") and not p["tts"])):
        raise ValueError("Invalid speed, target, jitter, fast or tts settings")
    return p


def expand(runs):
    for run in runs:
        grid = run.get("grid", {})
        if any(not isinstance(values, list) or not values for values in grid.values()):
            raise ValueError("Expected nonempty parameter grid arrays")
        for index, values in enumerate(itertools.product(*grid.values())):
            yield {**run, "id": run["id"] + (f"-{index:03}" if grid else ""),
                   "params": {**run.get("params", {}), **dict(zip(grid, values))}}


def invoke(plan, base, folder, p):
    probe = (base / plan["probe"]).resolve()
    command = [str(probe), "--models", str((base / plan["models"]).resolve()),
               "--input", str(folder / "input.pcm"), "--output", str(folder / "metrics.json"),
               "--target", p["target"], "--preset", p["preset"]]
    command += ["--" + key for key in ("fast", "tts") if p[key]]
    env = {k: v for k, v in os.environ.items() if not k.startswith("OI_LAB_")}
    injected = {"OI_LAB_TRACE": "1", **{"OI_LAB_" + k.upper() + "_MS": str(p[k+"Ms"])
                                         for k in ("jitter", "asr", "mt", "tts")}}
    provenance = dict(command=command, probeSha256=digest(probe.read_bytes()), env=injected)
    write(folder / "invocation.json", provenance)
    with (folder/"stderr.log").open("wb") as log:
        status = subprocess.run(command, stderr=log, env={**env, **injected},
                                timeout=plan.get("timeoutSec", 900)).returncode
    if status not in (0, 5, 7):
        raise RuntimeError(f"Probe exited {status}, see {folder}/stderr.log")
    return dict(**provenance, exitCode=status)


def execute(path, out):
    base = path.resolve().parent
    plan = read(path)
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    write(out/"plan.json", plan)
    data = (base/plan["pcm"]).read_bytes()
    raw = (base/plan["reference"]).read_bytes()
    ref = normalize(json.loads(raw), len(data))
    results = {}
    report = dict(schema=1, python=platform.python_version(), **version(),
                  runner={f.name: digest(f.read_bytes()) for f in Path(__file__).parent.glob("*.py")},
                  pcmSha256=digest(data), referenceSha256=digest(raw), runs=[], passed=False)
    if any(r["mode"] == "cli" for r in plan["runs"]):
        models = base/plan["models"]
        report["models"] = {}
        for file in sorted(models.rglob("*")):
            if file.suffix.lower() in {".gguf", ".onnx", ".txt", ".data"} and file.is_file():
                h = hashlib.sha256()
                with file.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1 << 20), b""):
                        h.update(chunk)
                report["models"][file.relative_to(models).as_posix()] = h.hexdigest()
    for spec in expand(plan["runs"]):
        key, mode = spec["id"], spec["mode"]
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", key) or key in results:
            raise ValueError("Unsafe or duplicate run id")
        folder = out/key
        folder.mkdir()
        p = parameters(mode, spec["params"])
        metrics_path = folder/"metrics.json"
        provenance = {}
        if mode == "simulate":
            parent = results[spec["from"]]
            pcm, reference = (out/parent["id"]/"input.pcm").read_bytes(), parent["reference"]
            provenance["from"] = parent["id"]
            write(metrics_path, simulate(parent["metrics"], p))
        else:
            pcm, reference = transform(data, ref, p) if mode != "import" else (data, ref)
        (folder/"input.pcm").write_bytes(pcm)
        write(folder/"reference.json", reference)
        if mode == "cli":
            provenance = invoke(plan, base, folder, p)
        elif mode == "import":
            metrics_path.write_bytes((base/spec["metrics"]).read_bytes())
        metrics, scores, errors = {}, {}, []
        if mode != "prepare":
            metrics = read(metrics_path)
            provenance["metricsSha256"] = digest(metrics_path.read_bytes())
            scores = score(reference, metrics)
            baseline = results[spec["baseline"]]["scores"] if "baseline" in spec else None
            limits = {**LIMITS, **plan.get("limits", {}), **spec.get("limits", {})}
            errors = regressions(scores, limits, baseline, spec.get("tolerance"))
            if mode == "cli":
                if provenance["exitCode"]:
                    errors.append(f"probe exit {provenance['exitCode']}")
                if not metrics.get("labTrace"):
                    errors.append("Missing labTrace. Check probe build.")
        row = dict(id=key, mode=mode, params=p, durationMs=reference["durationMs"],
                   pcmSha256=digest(pcm), reference=reference, metrics=metrics, scores=scores,
                   regressions=errors, passed=not errors, provenance=provenance)
        results[key] = row
        report["runs"].append(row)
        write(out/"report.json", report)
    if not results:
        raise ValueError("Plan has no runs")
    report["passed"] = all(r["passed"] for r in results.values())
    write(out/"report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = execute(args.plan, args.out)
    print(args.out / "report.json")
    raise SystemExit(0 if result["passed"] else 1)
