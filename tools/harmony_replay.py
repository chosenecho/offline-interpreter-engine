"""Stage synthetic test data in a debug validation HAP, or retrieve and score a selected run."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import uuid

from check_models import MANIFEST, select_files, check
from score_soak import score_file
from score_speaker import read, score_pairs

FILES = "data/storage/el2/base/haps/entry/files"
ROOT = FILES + "/oi-validation"
SINGLE = "01_single_speaker_talk.pcm"
DIALOG = "02_two_speaker_dialog.pcm"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def inputs(models, fixtures):
    files = select_files(models, read(MANIFEST)["files"])
    for item in files:
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*/[a-zA-Z0-9_][a-zA-Z0-9_.-]*", item["path"]):
            raise ValueError("Unexpected model path")
    problems = check(models, files, True)
    if problems:
        raise ValueError("\n".join(problems))
    result = {"models/" + item["path"]: (models / item["path"], item["sha256"]) for item in files}
    for speakers, name in enumerate((SINGLE, DIALOG), start=1):
        pcm = fixtures / name
        ref = read(pcm.with_suffix(".ref.json"))
        size = pcm.stat().st_size
        if (ref["fileName"] != name or ref["sampleRate"] != 16000 or ref["expectedSpeakers"] != speakers or
                size < 160000 or size % 2 or abs(size - 32 * ref["durationMs"]) > 32):
            raise ValueError(f"Check fixture and labels for {name}")
        result[name] = (pcm, digest(pcm))
    return result


class Device:
    def __init__(self, args):
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+", args.bundle):
            raise ValueError("Expected a dotted validation application bundle")
        self.bundle = args.bundle
        self.prefix = [args.tool, "-t", args.serial]

    def run(self, *parts):
        proc = subprocess.run([*self.prefix, *parts], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              check=True, timeout=900)
        return proc.stdout.decode("utf-8", errors="replace").strip()

    def shell(self, command):
        text = self.run("shell", "-b", self.bundle, command + "; echo OI_EXIT=$?")
        if not text.endswith("OI_EXIT=0"):
            raise RuntimeError("Device operation failed. Check the selected debug bundle and storage space.")
        return text[:-len("OI_EXIT=0")].strip()

    def remote_digest(self, path):
        text = self.shell("sha256sum " + path)
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?.+", text)
        if not match:
            raise RuntimeError("Missing device digest")
        return match[1].lower()

    def stage(self, files):
        existing = self.shell(f"if test -e {ROOT}; then echo present; else echo absent; fi")
        if existing not in ("absent", "present"):
            raise RuntimeError("Cannot determine test data state")
        fresh = existing == "absent"
        dest = FILES + "/oi-upload-" + uuid.uuid4().hex if fresh else ROOT
        if fresh:
            self.shell(f"mkdir {dest}")
            print("New staging directory:", dest, flush=True)
            dirs = sorted({name.rsplit("/", 1)[0] for name in files if "/" in name})
            for subdir in dirs:
                self.shell(f"mkdir -p {dest}/{subdir}")
        for name, (path, checksum) in files.items():
            remote = f"{dest}/{name}"
            if fresh:
                self.run("file", "send", "-b", self.bundle, path, remote.rsplit("/", 1)[0] + "/")
            if self.remote_digest(remote) != checksum:
                raise ValueError(f"Device content mismatch: {name}. Existing data was not replaced.")
        if fresh:
            self.shell(f"test ! -e {ROOT} && mv {dest} {ROOT}")
        print(f"Verified {len(files)} inputs. Start a replay from the validation app.")

    def fetch(self, path, local):
        expected = self.remote_digest(path)
        self.run("file", "recv", "-b", self.bundle, path, local)
        if digest(local) != expected or expected != self.remote_digest(path):
            raise ValueError("Report changed during transfer. Wait for the app to finish.")


def collect(device, args):
    if not re.fullmatch(r"[0-9]{1,22}", args.run_id):
        raise ValueError("Use the numeric run ID shown by the validation app")
    prefix = ROOT + "/run-" + args.run_id
    if device.remote_digest(ROOT + "/" + DIALOG) != digest(args.fixtures / DIALOG):
        raise ValueError("The local dialogue differs from the staged PCM")
    out = args.reports
    out.mkdir(parents=True, exist_ok=False)
    if args.mode == "speaker":
        if device.remote_digest(ROOT + "/" + SINGLE) != digest(args.fixtures / SINGLE):
            raise ValueError("The local enrollment clip differs from the staged PCM")
        for mode in ("off", "on"):
            device.fetch(prefix + "-" + mode + ".json", out / (mode + ".json"))
        result = score_pairs(read((args.fixtures / DIALOG).with_suffix(".ref.json")),
                             [(read(out / "off.json"), read(out / "on.json"))])
    else:
        device.fetch(prefix + ".jsonl", out / "soak.jsonl")
        result = score_file(out / "soak.jsonl", 1800 if args.mode == "long" else 60, args.max_gap)
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if not result["passed"]:
        raise ValueError("Replay failed. See summary.json")
    print("Callback checks passed:", out / "summary.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", default="hdc")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--bundle", default="org.offlineinterpreter.validation")
    parser.add_argument("--fixtures", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    stage = actions.add_parser("stage", help="Verify locally and copy only missing test directories")
    stage.add_argument("--models", type=Path, required=True)
    fetch = actions.add_parser("collect", help="Fetch one completed report without changing the device")
    fetch.add_argument("--run-id", required=True)
    fetch.add_argument("--mode", choices=("speaker", "short", "long"), required=True)
    fetch.add_argument("--reports", type=Path, required=True)
    fetch.add_argument("--max-gap", type=int, default=60)
    options = parser.parse_args()
    target = Device(options)
    if options.action == "stage":
        target.stage(inputs(options.models, options.fixtures))
    else:
        collect(target, options)
