"""Upload the host source snapshot and queue a CPU build on the private pc worker."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
PC = Path("C:/WorkSpace/pc/pc.py")
LAB = "/opt/interpreter-lab"
WORK = "/mnt/d/Compute/work"


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def queue(command):
    run(sys.executable, "-X", "utf8", PC, "run", "set -e; " + command)


def sync_inputs():
    entries = json.loads((ROOT / "models/manifest.json").read_text())["files"]
    files = [ROOT / "out/models" / item["path"] for item in entries]
    files += [ROOT / "out/fixtures" / (stem + ext)
              for stem in ("01_single_speaker_talk", "02_two_speaker_dialog")
              for ext in (".pcm", ".ref.json")]
    if len(set(f.name for f in files)) != len(files):
        raise ValueError("Input basenames must be unique")
    run("ssh", "pc-gpu", f"wsl.exe -d Ubuntu -u root -- mkdir -p {WORK}/oi-files")
    run("scp", *files, "pc-gpu:D:/Compute/work/oi-files/")


def snapshot(archive):
    # Only repository host sources, plus code under tools/lab still under development.
    # Host CTest directly includes the Harmony dispatch and audio simulation headers.
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "CMakeLists.txt", "cmake", "examples",
         "include", "src", "tests", "models/manifest.json", "third_party", "tools",
         "harmony/sdk/src/main/cpp/*.h"],
        cwd=ROOT).decode().split("\0")
    files = {ROOT / path for path in paths if path}
    extensions = {".py", ".sh", ".cpp", ".h", ".json", ".md", ".html", ".js", ".css", ".ps1"}
    for folder in ("lab", "lab_worker", "lab_gpu", "lab_device"):
        files.update(p for p in (ROOT / "tools" / folder).rglob("*")
                     if p.suffix in extensions and not set(p.parts) & {"node_modules", ".venv", "results"})
    files.add(ROOT / "tools/simulate_pcm.cpp")
    with tarfile.open(archive, "w") as tar:
        for path in sorted(files):
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(ROOT):
                tar.add(path, arcname=path.relative_to(ROOT), recursive=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", action="store_true", help="upload generated fixtures and Q4 weights")
    parser.add_argument("--stage", action="store_true", help="stage uploaded inputs after baseline bootstrap")
    parser.add_argument("--baseline", action="store_true", help="reuse installed baseline and its build")
    parser.add_argument("--replay", action="store_true", help="also run both samples with speech gates")
    parser.add_argument("--sync-only", action="store_true", help="refresh current sources without compiling")
    args = parser.parse_args()
    if args.sync_only and (args.replay or args.baseline):
        parser.error("--sync-only is for current sources without replay")
    if args.inputs:
        sync_inputs()
    tag = uuid4().hex[:12]
    out = ROOT / "out/lab_worker"
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f"oi-{tag}.tar"
    snapshot(archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    print(f"snapshot={archive} sha256={digest}", flush=True)
    run("scp", archive, "pc-gpu:D:/Compute/work/")
    src, build = ("baseline", "build") if args.baseline else ("current", "build-current")
    steps = [
        f"cd {LAB}",
        f"echo '{digest}  {WORK}/{archive.name}' | sha256sum -c -",
        f"mkdir snapshot-{tag}",
        f"tar -xf {WORK}/{archive.name} -C snapshot-{tag}",
    ]
    if args.stage or args.inputs:
        steps.append(f"python3 snapshot-{tag}/tools/lab_worker/stage.py")
    if not args.baseline:
        # Keep a stable CMake source path, and avoid stale removed files.
        steps += [
            f"ln -s snapshot-{tag} link-{tag}",
            f"mv -Tf link-{tag} current",
        ]
    if not args.baseline and not args.sync_only:
        steps += [
            f"cmake -S current -B {build} -DCMAKE_BUILD_TYPE=Release "
            f"-DLLAMA_CPP_DIR={LAB}/llama -DOFFLINE_AI_BUILD_TESTS=ON -DOFFLINE_AI_BUILD_CLI=ON",
            f"cmake --build {build} --parallel 6 --target interpreter_probe",
        ]
    if args.replay:
        steps.append(f"sed -i 's/\\r$//' snapshot-{tag}/tools/lab_worker/replay.sh")
        steps.append(f'cd "$job"; bash {LAB}/snapshot-{tag}/tools/lab_worker/replay.sh {src} {build}')
    queue('job="$PWD"; ' + "; ".join(steps))


if __name__ == "__main__":
    main()
