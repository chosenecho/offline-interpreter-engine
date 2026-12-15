"""Verify isolated demo inputs and collect a complete Q4/Q8 real-time replay pair."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from check_models import MANIFEST, select_files, verify
from score_replay import replay_id
from harmony_replay import Device, FILES, SINGLE, DIALOG, digest

BASE = FILES + "/q4accept"
DECODERS = ("q4_k_m", "q8_0")


def inputs(models, fixtures):
    specs = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    files = {}
    for variant in DECODERS:
        for entry in select_files(models, specs, variant):
            name = entry["path"]
            if not entry["required"] or name in files:
                continue
            path = models / name
            verify(path, entry)
            files[name] = (path, entry["sha256"])
    for name in (SINGLE, DIALOG):
        pcm = fixtures / name
        ref = json.loads(pcm.with_suffix(".ref.json").read_text(encoding="utf-8"))
        if ref["fileName"] != name or ref["sampleRate"] != 16000 or abs(pcm.stat().st_size - 32 * ref["durationMs"]) > 32:
            raise ValueError(name)
        files[name] = (pcm, digest(pcm))
    return files


def stage(device, files):
    device.shell(f"mkdir -p {BASE}")
    for name, (path, expected) in files.items():
        target = BASE + "/" + name
        if device.shell(f"if test -e {target}; then echo present; else echo missing; fi") == "missing":
            device.shell("mkdir -p " + target.rsplit("/", 1)[0])
            device.run("file", "send", "-b", device.bundle, path.resolve(), target)
        if device.remote_digest(target) != expected:
            raise ValueError(f"Unexpected existing input: {name}")


def check_playback(rows):
    expected = [(speed, index) for speed in (1.0, 1.4) for index in range(8)]
    if len(rows) != len(expected):
        raise ValueError("Incomplete headphone playback sequence")
    for row, (speed, index) in zip(rows, expected):
        rate, item, status, reason, elapsed = row.split()
        if ((float(rate), int(item)) != (speed, index) or
                (status, reason) != ("COMPLETED", "drained") or int(elapsed) <= 0):
            raise ValueError(f"Failed headphone playback: {row}")


def collect(device, args):
    def completion():
        raw = device.shell(f"test ! -e {BASE}/failed.txt && cat {BASE}/done.txt")
        if raw == "ok":
            raise ValueError("Legacy done.txt: rebuild MatrixReplay and rerun before collecting")
        return json.loads(raw)

    marker = completion()
    uid = replay_id(marker["runId"])
    manual, speech, variants = marker["manual"], marker["speech"], marker["variants"]
    if type(manual) is not bool or type(speech) is not bool or variants not in ([DECODERS[0]], list(DECODERS)):
        raise ValueError("Invalid replay completion marker")
    args.reports.mkdir(parents=True, exist_ok=False)
    failures = []
    for variant in variants:
        out = args.reports / variant
        out.mkdir()
        device.fetch(f"{BASE}/{variant}.status.json", out / "status.json")
        state = json.loads((out / "status.json").read_text(encoding="utf-8"))
        if replay_id(state.get("runId")) != uid:
            raise ValueError("Status does not match completed runId")
        for key in ("asrBackend", "translatorBackend"):
            if not state[key].endswith("-" + args.backend + ")"):
                raise ValueError(f"Unexpected {key}: {state[key]}")
        if manual:
            device.fetch(f"{BASE}/{variant}.playback.json", out / "playback.json")
            check_playback(json.loads((out / "playback.json").read_text(encoding="utf-8")))
            if completion() != marker:
                raise ValueError("Playback changed during collection")
            continue
        for name in (SINGLE, DIALOG):
            metrics = Path(name).stem + ".metrics.json"
            device.fetch(f"{BASE}/{variant}-{metrics}", out / metrics)
            report = json.loads((out / metrics).read_text(encoding="utf-8"))
            if report.get("fileName") != name or not report.get("turns"):
                raise ValueError(name)
            if replay_id(report.get("runId")) != uid or report.get("speechRequired") is not speech:
                raise ValueError(f"{name}: metrics do not match completed runId or speech mode")
        if completion() != marker:
            raise ValueError("Replay changed during collection")
        cmd = [sys.executable, str(Path(__file__).with_name("score_replay.py")),
               "--fixtures-dir", args.fixtures, "--metrics-dir", out, "--gate", "--gate-require-ref-boundaries",
               "--save-baseline", out / "result.json"]
        if speech:
            cmd.append("--gate-require-speech")
        with (out / "gate.log").open("w", encoding="utf-8") as log:
            if subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode:
                failures.append(variant)
    if failures:
        raise SystemExit("Failed gates: " + ", ".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--tool", default="hdc")
    parser.add_argument("--bundle", default="org.offlineinterpreter.demo")
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("stage")
    fetch = actions.add_parser("collect")
    fetch.add_argument("--backend", choices=("cpu", "kleidiai"), required=True)
    fetch.add_argument("--reports", type=Path, required=True)
    args = parser.parse_args()
    target = Device(args)
    files = inputs(args.models, args.fixtures)
    if args.action == "stage":
        stage(target, files)
    else:
        for name, (_, expected) in files.items():
            if target.remote_digest(BASE + "/" + name) != expected:
                raise ValueError(name)
        collect(target, args)
