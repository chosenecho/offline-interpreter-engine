"""Stage one model set and run repeatable real-time CLI checks on a selected test device."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import uuid

from build import check_elf
from check_models import MANIFEST, check
from score_speaker import read, score_pairs


def run_replay(args):
    android = args.platform == "android"
    prefix = [args.tool or ("adb" if android else "hdc"), "-s" if android else "-t", args.serial]
    speaker = getattr(args, "speaker", False)
    binary = "test_replay_sdk" if speaker else "interpreter_probe"
    probe = args.directory / binary
    check_elf(probe, args.abi)
    check_elf(args.runtime, args.abi)
    staging = {binary: probe, "libonnxruntime.so": args.runtime}
    if not android:
        # The OHOS ONNX Runtime shared object depends on the SDK's shared libc++.
        cpp = args.runtime.with_name("libc++_shared.so")
        check_elf(cpp, args.abi)
        staging[cpp.name] = cpp
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    problems = check(args.models, manifest["files"], args.tts or speaker)
    if problems:
        raise ValueError("\n".join(problems))
    inputs = {}
    for path in args.input:
        if not path.is_file() or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*\.(pcm|wav)", path.name):
            raise ValueError(f"Expected a simple PCM or WAV filename: {path}")
        if path.stem in inputs:
            raise ValueError(f"Duplicate sample: {path.stem}")
        inputs[path.stem] = path
    if speaker:
        if len(inputs) != 2 or args.target != "zh" or any(p.suffix != ".pcm" for p in args.input):
            raise ValueError("Expected --target zh and two PCM files: enrollment then A/B dialogue")
        enroll, dialogue = args.input
        ref = read(dialogue.with_suffix(".ref.json"))
        if (enroll.stat().st_size < 160000 or enroll.stat().st_size % 2 or
                dialogue.name != ref["fileName"] or dialogue.stat().st_size % 2 or
                abs(dialogue.stat().st_size - 32 * ref["durationMs"]) > 32):
            raise ValueError("Check enrollment length and dialogue labels")
    for item in manifest["files"]:
        if item["required"] or args.tts or speaker:
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*", item["path"]):
                raise ValueError("Unexpected manifest path")
            staging["models/" + item["path"]] = args.models / item["path"]
    staging.update({p.name: p for p in inputs.values()})
    args.reports.mkdir(parents=True, exist_ok=False)
    remote = "/data/local/tmp/oi-replay-" + uuid.uuid4().hex

    def run(*cmd):
        result = subprocess.run([*prefix, *cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                check=True, timeout=args.timeout)
        return result.stdout.decode("utf-8", errors="replace").strip()

    def shell(command):
        result = run("shell", command + "; echo OI_EXIT=$?")
        if not re.search(r"OI_EXIT=0\s*$", result):
            raise RuntimeError(f"Device command failed: {result[-300:]}")

    shell(f"mkdir -m 700 {remote}")
    try:
        dirs = sorted({str(Path(k).parent.as_posix()) for k in staging if "/" in k})
        shell(f"cd {remote} && mkdir -p " + " ".join(dirs))
        for dest, src in staging.items():
            run(*(["push"] if android else ["file", "send"]), src, f"{remote}/{dest}")
        shell(f"chmod 700 {remote}/{binary}")
        pairs = []
        flags = " --tts" if args.tts else ""
        for index in range(1, args.repeat + 1):
            out = args.reports / f"run-{index}"
            out.mkdir()
            if speaker:
                pair = []
                for mode in ("off", "on"):
                    print(f"Run {index} / filter {mode}", flush=True)
                    name = f"speaker-{index}-{mode}.json"
                    shell(f"cd {remote} && LD_LIBRARY_PATH={remote} ./{binary} models "
                          f"{dialogue.name} --speaker {enroll.name} {mode} {name} >probe.log 2>&1")
                    local = out / f"{mode}.json"
                    run(*(["pull"] if android else ["file", "recv"]), f"{remote}/{name}", local)
                    pair.append(read(local))
                pairs.append(pair)
                continue
            for stem, path in inputs.items():
                print(f"Run {index} / {path.name}", flush=True)
                name = f"{index}-{stem}.json"
                shell(f"cd {remote} && LD_LIBRARY_PATH={remote} ./interpreter_probe --models models "
                      f"--target {args.target} --input {path.name} --output {name}{flags} 2>probe.log")
                with tempfile.TemporaryDirectory() as tmp:
                    local = Path(tmp) / name
                    run(*(["pull"] if android else ["file", "recv"]), f"{remote}/{name}", local)
                    report = json.loads(local.read_text(encoding="utf-8"))
                    if report.get("fileName") != path.name or not report.get("turns"):
                        raise ValueError("Empty or mismatched report")
                    (out / f"{stem}.metrics.json").write_bytes(local.read_bytes())
    finally:
        # Only remove the fresh, literal UUID path created by this invocation.
        shell(f"rm -rf {remote}")
    if speaker:
        report = score_pairs(ref, pairs)
        (args.reports / "speaker.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        if not report["passed"]:
            raise ValueError("Unexpected or missing audio callbacks; see speaker.json")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("platform", choices=["android", "ohos"])
    p.add_argument("directory", type=Path)
    p.add_argument("--serial", required=True)
    p.add_argument("--tool")
    p.add_argument("--abi", choices=["arm64-v8a", "x86_64"], default="arm64-v8a")
    p.add_argument("--models", type=Path, required=True)
    p.add_argument("--input", type=Path, required=True, nargs="+")
    p.add_argument("--reports", type=Path, required=True)
    p.add_argument("--runtime", type=Path, required=True)
    p.add_argument("--target", choices=["zh", "en"], default="zh")
    p.add_argument("--tts", action="store_true")
    p.add_argument("--speaker", action="store_true", help="Run filter off/on pairs with A.pcm and dialogue.pcm")
    p.add_argument("--repeat", type=int, default=3)
    p.add_argument("--timeout", type=int, default=900, help="Seconds per command or transfer")
    options = p.parse_args()
    if min(options.repeat, options.timeout) < 1:
        p.error("repeat and timeout must be positive")
    run_replay(options)
