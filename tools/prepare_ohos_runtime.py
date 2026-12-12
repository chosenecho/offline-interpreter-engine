"""Verify the complete upstream OHOS ORT archive before taking its one runtime library."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tempfile
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.16.3"
BASE = "https://github.com/csukuangfj/onnxruntime-libs/releases/download/v" + VERSION
MAX_ARCHIVE = 32 * 1024 * 1024


def checked_library(data, abi, lock, third_party):
    stem = f"onnxruntime-ohos-{abi}-{VERSION}"
    url = f"{BASE}/{stem}.zip"
    if hashlib.sha256(data).hexdigest() != lock["upstreamSha256"][url]:
        raise ValueError(f"Unexpected SHA-256 for {stem}.zip")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.read(stem + "/VERSION_NUMBER").decode().strip() != VERSION:
            raise ValueError("Unexpected ORT version")
        if z.read(stem + "/GIT_COMMIT_ID").decode().strip() != lock["ohosOrtCommit"]:
            raise ValueError("Unexpected ORT commit")
        for name, local in (("LICENSE", "notices/onnxruntime.txt"),
                            ("ThirdPartyNotices.txt", "notices/ort-ohos-1.16.3.txt"),
                            ("include/onnxruntime_c_api.h", "onnxruntime_c_api.h")):
            if z.read(f"{stem}/{name}") != (third_party / local).read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError(f"ORT input differs from {local}")
        library = z.read(stem + "/lib/libonnxruntime.so")
        if hashlib.sha256(library).hexdigest() != lock["librarySha256"][f"ohos/{abi}/libonnxruntime.so"]:
            raise ValueError(f"Unexpected ORT library for {abi}")
        return library


def stage(cache, abi, output):
    third_party = ROOT / "third_party"
    lock = json.loads((third_party / "mobile-runtime-lock.json").read_text(encoding="utf-8"))
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"onnxruntime-ohos-{abi}-{VERSION}.zip"
    if path.exists():
        with path.open("rb") as source:
            data = source.read(MAX_ARCHIVE + 1)
        library = checked_library(data, abi, lock, third_party)
    else:
        with urlopen(f"{BASE}/{path.name}", timeout=90) as response:
            data = response.read(MAX_ARCHIVE + 1)
        library = checked_library(data, abi, lock, third_party)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            verified = Path(tmp) / path.name
            verified.write_bytes(data)
            verified.replace(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as dest:
        dest.write(library)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache", type=Path)
    p.add_argument("abi", choices=("arm64-v8a", "x86_64"))
    p.add_argument("output", type=Path)
    args = p.parse_args()
    stage(args.cache, args.abi, args.output)
    print(f"Verified {args.abi} ORT archive, revision, C API header, notices and shared library")
