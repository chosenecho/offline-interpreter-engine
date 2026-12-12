"""Run native C++ tests on an explicitly selected, authorized target."""
import argparse
from pathlib import Path
import re
import subprocess
import uuid

from build import TESTS, check_elf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=["android", "ohos"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--abi", choices=["arm64-v8a", "x86_64"], default="arm64-v8a")
    parser.add_argument("--tool", help="Path to adb or hdc")
    args = parser.parse_args()
    android = args.platform == "android"
    cmd = [args.tool or ("adb" if android else "hdc"), "-s" if android else "-t", args.serial]
    for test in TESTS:
        check_elf(args.directory / test, args.abi)
    remote = f"/data/local/tmp/oi-test-{uuid.uuid4().hex}"

    def run(*values):
        proc = subprocess.run([*cmd, *values], check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=240)
        return proc.stdout.decode("utf-8", errors="replace").strip()

    run("shell", f"mkdir {remote}")
    failures = []
    try:
        for test in TESTS:
            path = f"{remote}/{test}"
            run(*(["push"] if android else ["file", "send"]), args.directory / test, path)
            log = run("shell", f"chmod 700 {path} && TMPDIR={remote} {path}; echo OI_EXIT=$?")
            print(f"[{test}]\n{log}")
            # hdc can return zero even on shell failures.
            if not re.search(r"OI_EXIT=0\s*$", log):
                failures.append(test)
    finally:
        run("shell", "rm -f " + " ".join(f"{remote}/{test}" for test in TESTS) + f" && rmdir {remote}")
    if failures:
        raise SystemExit(f"Failed: {', '.join(failures)}")


if __name__ == "__main__":
    main()
