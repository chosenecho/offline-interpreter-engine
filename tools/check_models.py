"""Validate a local model directory without downloading files or running inference."""
import argparse
import hashlib
import json
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[1] / "models/manifest.json"


def check(root, files, tts=False):
    errors = []
    for item in files:
        if not item["required"] and not tts:
            continue
        path = root / item["path"]
        try:
            if not path.is_file() or path.stat().st_size != item["bytes"]:
                raise ValueError(f"missing or wrong size (expected {item['bytes']} bytes)")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != item["sha256"]:
                raise ValueError("SHA-256 mismatch")
        except (OSError, ValueError) as exc:
            errors.append(f"{item['component']}: {path}: {exc}. Restore from {item['source']}")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--tts", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    problems = check(args.root, manifest["files"], args.tts)
    if problems:
        parser.exit(1, "\n".join(problems) + "\n")
    print(f"Model files verified ({manifest['version']}, tts={args.tts})")
