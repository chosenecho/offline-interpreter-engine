"""Assemble a verified CPU model directory from exports and source files."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from urllib.parse import urlsplit

from check_models import MANIFEST, quantize, select_files, verify


def fetch(url, cache, spec, download):
    filename = Path(urlsplit(url).path).name
    path = cache / filename
    if not path.exists():
        if not download:
            raise FileNotFoundError(f"Missing {path}. Supply it or use --download for {url}")
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            partial = Path(tmp) / "download"
            print(f"Downloading {filename} ({spec['bytes']} bytes)", flush=True)
            subprocess.run(["curl", "--fail", "--location", "--proto", "=https",
                            "--retry", "2", "--connect-timeout", "30", "--max-time", "1800",
                            "--max-filesize", str(spec["bytes"]), "--output", partial, url], check=True)
            verify(partial, spec)
            partial.rename(path)
    else:
        verify(path, spec)
    return path


def unpack(archive, entries, stage):
    # Only read the expected regular files. Never use archive paths as destinations.
    members = {archive.name.removesuffix(".tar.bz2") + "/" + Path(x["path"]).name: x
               for x in entries}
    with tarfile.open(archive, "r|bz2") as tar:
        for member in tar:
            item = members.pop(member.name, None)
            if not item:
                continue
            if not member.isfile() or member.size != item["bytes"]:
                raise ValueError(f"Unexpected member type or size: {member.name}")
            target = stage / item["path"]
            with tar.extractfile(member) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            verify(target, item)
            if not members:
                return
    raise ValueError(f"Missing members: {sorted(members)}")


def prepare(manifest, root, exports, cache, tts=False, download=False, quantizer=None):
    if root.exists() or root.is_symlink():
        raise FileExistsError(f"Choose a new model directory: {root}")
    if cache.resolve().is_relative_to(root.resolve()):
        raise ValueError("Keep the download cache outside the model directory")
    groups = defaultdict(list)
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp) / "models"
        stage.mkdir()
        for item in select_files(exports, manifest["files"], exports=True):
            if not item["required"] and not tts:
                continue
            target = stage / item["path"]
            if not target.resolve().is_relative_to(stage.resolve()):
                raise ValueError(f"Invalid manifest destination: {item['path']}")
            target.parent.mkdir(parents=True, exist_ok=True)
            if item["component"] in ("asr_encoder", "asr_decoder"):
                source = exports / target.name
                if not source.is_file():
                    raise FileNotFoundError(f"Run tools/export_qwen3_asr.py first. Missing {source}")
                shutil.copyfile(source, target)
                try:
                    verify(target, item)
                except ValueError as exc:
                    raise ValueError(f"Check ASR export {source}: {exc}") from exc
            else:
                groups[item["source"]].append(item)

        for url, entries in groups.items():
            name = Path(urlsplit(url).path).name
            try:
                if name in manifest["archives"]:
                    archive = fetch(url, cache, manifest["archives"][name], download)
                    unpack(archive, entries, stage)
                else:
                    if len(entries) != 1 or name.endswith(".tar.bz2"):
                        raise ValueError("Missing archive metadata")
                    item = entries[0]
                    source = fetch(url, cache, item, download)
                    target = stage / item["path"]
                    shutil.copyfile(source, target)
                    verify(target, item)
            except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError) as exc:
                raise ValueError(f"Check {name} in {cache}: {exc}") from exc
        if quantizer:
            decoder = next(item for item in manifest["files"] if item["component"] == "asr_decoder")
            if not (stage / decoder["path"]).exists():
                quantize(stage, manifest["files"], quantizer.resolve(strict=True))
                (stage / decoder["fallback"]["path"]).unlink()
        stage.rename(root)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path, help="New destination, e.g. out/models")
    p.add_argument("--asr-dir", type=Path, required=True, help="Local Qwen3-ASR export directory")
    p.add_argument("--cache", type=Path, default=Path("out/downloads"), help="Raw files and tarballs")
    p.add_argument("--download", action="store_true", help="Use curl for missing sources over HTTPS")
    p.add_argument("--tts", action="store_true", help="Include Matcha, vocoder and lexicons")
    p.add_argument("--quantize", type=Path, help="Convert verified Q8 export to Q4_K_M using llama-quantize")
    args = p.parse_args()
    try:
        prepare(json.loads(MANIFEST.read_text(encoding="utf-8")), args.root,
                args.asr_dir, args.cache, args.tts, args.download, args.quantize)
    except (ValueError, OSError) as exc:
        p.exit(1, f"{exc}\n")
    print(f"Verified model directory ready: {args.root}")
