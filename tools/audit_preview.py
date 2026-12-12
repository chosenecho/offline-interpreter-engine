"""Check local preview contents before copying or extracting a release candidate."""
import argparse
import hashlib
import io
import re
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

BLOCKED = {".pcm", ".wav", ".mp3", ".flac", ".m4a", ".ogg", ".opus", ".aac", ".mp4",
           ".gguf", ".onnx", ".ort", ".safetensors", ".omc", ".pt", ".pth", ".tflite",
           ".p12", ".pfx", ".p7b", ".cer", ".pem", ".jks", ".keystore", ".key", ".crt",
           ".rsa", ".dsa", ".ec", ".sf", ".hsp", ".db", ".sqlite", ".npy", ".npz"}
ZIP_FORMATS = {".zip", ".aar", ".jar", ".apk", ".hap"}
PRIVATE_KEY = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
# __FILE__ survives symbol stripping. Never echo the matched path.
DRIVE = re.compile(rb"(?<![a-zA-Z])[a-zA-Z]:[/\\][a-zA-Z0-9_.-]+[/\\]")
LIMIT = 512 * 1024 * 1024


def member(name, seen):
    parts = name.rstrip("/").split("/")
    if (not name or "\\" in name or ":" in name or any(p in ("", ".", "..") for p in parts)
            or name.casefold() in seen):
        raise ValueError("Unsafe or duplicate archive member")
    seen.add(name.casefold())


def scan(name, data, depth=0):
    if depth > 5 or len(data) > LIMIT:
        raise ValueError("Preview member exceeds audit bounds")
    suffix = PurePosixPath(name).suffix.lower()
    if suffix in BLOCKED or PurePosixPath(name).name.lower() in {
            "local.properties", "build-profile.signed.bak.json5", "id_rsa", "id_ed25519",
            "lexicon-us-en.txt", "lexicon.txt", "tokens.txt", ".env"}:
        raise ValueError(f"Unexpected private or separately supplied file: {name}")
    if suffix in ZIP_FORMATS or data.startswith(b"PK\x03\x04"):
        if suffix in (".apk", ".hap") and (b"APK Sig Block 42" in data or b"<hap sign block>" in data):
            raise ValueError(f"Signed sample: {name}")
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            seen = set()
            for item in z.infolist():
                member(item.filename, seen)
                if item.file_size > LIMIT or (item.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError("Invalid ZIP entry")
                if not item.is_dir():
                    scan(item.filename, z.read(item), depth + 1)
        return
    if suffix == ".har":
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            seen = set()
            for item in t:
                member(item.name, seen)
                if item.isdir():
                    continue
                if not item.isfile() or item.size > LIMIT:
                    raise ValueError("Invalid HAR entry")
                scan(item.name, t.extractfile(item).read(), depth + 1)
        return
    if PRIVATE_KEY.search(data):
        raise ValueError(f"Private key in {name}")
    if data.startswith(b"\x7fELF"):
        if DRIVE.search(data) or b"/Users/" in data or re.search(rb"/mnt/[a-zA-Z]/", data):
            raise ValueError(f"Absolute build path in {name}")
        if b"/home/" in data:
            # Pinned, unmodified upstream Linux-built OHOS runtime contains CI paths.
            if hashlib.sha256(data).hexdigest() not in {
                "f9fd9080a10f2b93323d597225fbaa63d06f93b384bdfdd7285db9a9115fcc2b",
                "80abf5a65b6f07977b7d994d79bf5dd380e3db51a947fc571c872c631331c18b",
            }:
                raise ValueError(f"Home directory in {name}")
    if re.search(rb"/[u]sers/[^/\s\x22\x27]+/", data.lower().replace(b"\\", b"/")):
        raise ValueError(f"User directory in {name}")


def verify_manifest(manifest, actual):
    expected = {}
    for line in manifest.decode("utf-8").splitlines():
        checksum, name = line.split("  ", 1)
        if name in expected or not re.fullmatch("[a-f0-9]{64}", checksum):
            raise ValueError("Invalid or duplicate SHA256SUMS entry")
        expected[name] = checksum
    if not expected or expected != actual:
        raise ValueError("SHA256SUMS differs from file set or contents")


def verify_directory(root):
    actual = {}
    for f in root.rglob("*"):
        if f.is_symlink():
            raise ValueError("Unexpected symlink in preview")
        if f.is_file() and f != root / "SHA256SUMS":
            name = f.relative_to(root).as_posix()
            data = f.read_bytes()
            scan(name, data)
            actual[name] = hashlib.sha256(data).hexdigest()
    verify_manifest((root / "SHA256SUMS").read_bytes(), actual)
    return len(actual)


def verify_archive(path, *, samples=False):
    with zipfile.ZipFile(path) as z:
        prefix = "offline-interpreter-samples/" if samples else "v0.1.0-alpha/"
        actual, seen = {}, set()
        for item in z.infolist():
            name = item.filename
            member(name, seen)
            if (not name.startswith(prefix) or item.file_size > LIMIT
                    or (item.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError("Unexpected archive layout")
            key = name[len(prefix):]
            if item.is_dir() or key == "SHA256SUMS":
                continue
            data = z.read(item)
            scan(key, data)
            actual[key] = hashlib.sha256(data).hexdigest()
        verify_manifest(z.read(prefix + "SHA256SUMS"), actual)
        return len(actual)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("preview", type=Path)
    cli.add_argument("--samples", action="store_true", help="Expect the separate consumer projects ZIP")
    args = cli.parse_args()
    target = args.preview
    count = verify_directory(target) if target.is_dir() else verify_archive(target, samples=args.samples)
    print(f"Verified {count} file hashes and scanned nested package contents")
