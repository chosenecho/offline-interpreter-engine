"""Validate a local model directory without downloading files or running inference."""
import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[1] / "models/manifest.json"


def verify(path, item):
    if not path.is_file() or path.stat().st_size != item["bytes"]:
        raise ValueError(f"missing or wrong size (expected {item['bytes']} bytes)")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != item["sha256"]:
        raise ValueError("SHA-256 mismatch")


def select_files(root, files, decoder="auto", exports=False):
    """Match native Q4-first lookup. An existing damaged Q4 must fail verification."""
    selected = []
    for item in files:
        if item.get("component") == "asr_decoder" and "fallback" in item:
            path = root / (Path(item["path"]).name if exports else item["path"])
            if decoder == "q8_0" or (decoder == "auto" and not path.exists()):
                item = item["fallback"]
        selected.append(item)
    return selected


def quantize(root, files, executable):
    item = next(f for f in files if f["component"] == "asr_decoder")
    dest = root / item["path"]
    source = root / item["fallback"]["path"]
    verify(source, item["fallback"])
    if dest.exists():
        verify(dest, item)
        return
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        output = Path(tmp) / dest.name
        subprocess.run([executable, "--allow-requantize", source, output, "Q4_K_M"], check=True)
        verify(output, item)
        # Publish atomically without replacing any concurrently generated file.
        dest.hardlink_to(output)


def check(root, files, tts=False, decoder="auto"):
    files = select_files(root, files, decoder)
    errors = []
    for item in files:
        if not item["required"] and not tts:
            continue
        path = root / item["path"]
        try:
            verify(path, item)
        except (OSError, ValueError) as exc:
            errors.append(f"{item['component']}: {path}: {exc}. Restore from {item['source']}")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--tts", action="store_true")
    parser.add_argument("--decoder", choices=("auto", "q4_k_m", "q8_0"), default="auto")
    parser.add_argument("--quantize", type=Path, help="Path to the pinned llama-quantize executable")
    parser.add_argument("--paths", action="store_true", help="Print selected relative paths only")
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if args.quantize:
        quantize(args.root, manifest["files"], args.quantize.resolve(strict=True))
    problems = check(args.root, manifest["files"], args.tts, args.decoder)
    if problems:
        parser.exit(1, "\n".join(problems) + "\n")
    if args.paths:
        for item in select_files(args.root, manifest["files"], args.decoder):
            if item["required"] or args.tts:
                print(item["path"])
        parser.exit()
    print(f"Model files verified ({manifest['version']}, tts={args.tts})")
