"""Linux-only offline smoke test for the CPU SDK with cold and warm model caches."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from check_models import MANIFEST, check


def audit(lines, allowed):
    # strace -f prefixes every line with a numeric pid. Fail closed on unknown
    # syscall names instead of silently ignoring new file or network activity.
    seen = set()
    for line in lines:
        body = re.sub(r"^\s*\d+\s+", "", line)
        if body.startswith(("<... ", "--- ", "+++ ")):
            continue
        name = body.partition("(")[0]
        seen.add(name)
        if name in {"execve", "access", "faccessat", "faccessat2", "newfstatat",
                    "stat", "lstat", "statx", "readlink", "readlinkat", "getcwd", "statfs"}:
            continue
        paths = re.findall(r'"([^"]*)"', body)
        if name in {"open", "openat"}:
            if not re.search(r"O_(WRONLY|RDWR|CREAT|TRUNC|TMPFILE|APPEND)", body):
                continue
            if len(paths) == 1 and paths[0].endswith(".tmp") and paths[0][:-4] in allowed:
                continue
        if name == "rename" and len(paths) == 2 and paths[1] in allowed and paths[0] == paths[1] + ".tmp":
            continue
        raise ValueError(f"Unexpected operation: {name}. Review on a test host.")
    if "execve" not in seen or not seen.intersection({"open", "openat"}):
        raise ValueError("No complete file trace found")


def run(directory, models, fixture, runtime):
    files = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    problems = check(models, files, tts=True)
    if problems:
        raise ValueError("\n".join(problems))
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = str(runtime.resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix="oi-offline-") as temp:
        root = Path(temp).resolve()
        staged = root / "models"
        allowed = set()
        for item in files:
            path = staged / item["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to((models / item["path"]).resolve(strict=True))
            if item["format"] == "onnx":
                allowed.add(str(path) + ".ort16.opt")

        for binary, extra in [("pcm_example", ["zh"]), ("test_replay_sdk", [])]:
            trace = root / "trace"
            cmd = ["unshare", "--user", "--map-root-user", "--net", "strace",
                   "-f", "-qq", "-s", "4096", "-e", "trace=%network,%file", "-o", trace,
                   directory.resolve() / binary, staged, fixture.resolve(), *extra]
            # Drop transcripts and loader output. Only aggregate results are printed.
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                  cwd=root, env=env, timeout=300)
            if proc.returncode:
                raise RuntimeError(f"{binary} failed ({proc.returncode}). Check Linux user namespaces, "
                                   "strace, the ONNX Runtime directory and the English PCM fixture.")
            audit(trace.read_text(encoding="utf-8").splitlines(), allowed if extra else set())
            actual = {str(p) for p in staged.rglob("*") if p.is_file() and not p.is_symlink()}
            if not actual.issubset(allowed):
                raise ValueError("Unexpected persistent model-directory file")
            print(f"{binary} passed offline, {len(actual)} graph cache files, no other writes observed.",
                  flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("directory", "models", "fixture", "runtime"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    run(args.directory, args.models, args.fixture, args.runtime)
