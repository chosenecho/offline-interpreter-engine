"""Export or verify the complete committed engine source without mobile SDKs or model files."""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
import zipfile

from audit_preview import LIMIT, member, scan

ROOT = Path(__file__).resolve().parents[1]
NAME = "offline-interpreter-engine"
VERSION = "0.1.0-alpha"
SOURCE = f"{NAME}-source-v{VERSION}.zip"
REQUIRED = {"LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "README.zh-CN.md",
            "CMakeLists.txt", "models/manifest.json", "include/offline_interpreter.h"}
TEXT = {".c", ".cpp", ".h", ".cmake", ".txt", ".md", ".json", ".json5", ".xml", ".svg",
        ".ets", ".ts", ".kt", ".gradle", ".pro", ".ps1", ".py", ".yml", ".yaml"}


def git(*args, root=ROOT):
    return subprocess.check_output(["git", "-C", root, *args]).decode("utf-8").strip()


def clean_head(root=ROOT):
    if Path(git("rev-parse", "--show-toplevel", root=root)).resolve() != root.resolve():
        raise ValueError("Run in the standalone engine repository")
    if git("status", "--porcelain", root=root):
        raise ValueError("Commit changes before packaging")
    return git("rev-parse", "HEAD", root=root)


def tree(root, revision):
    entries = subprocess.check_output(["git", "-C", root, "ls-tree", "-rz", revision])
    files = {}
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        mode, kind, oid = meta.decode("ascii").split()
        if mode not in ("100644", "100755") or kind != "blob":
            raise ValueError("Source tree must contain only regular files")
        files[path.decode("utf-8")] = oid
    if not REQUIRED.issubset(files):
        raise ValueError("Required engine source or documentation missing")
    return files


def check_text(name, data):
    path = PurePosixPath(name)
    if (path.name not in {"LICENSE", ".gitignore", ".gitattributes"} and path.suffix not in TEXT
            and name not in {"tools/lab_ui/index.html", "tools/lab_worker/replay.sh"}):
        raise ValueError(f"Unexpected source file type: {name}")
    if b"\0" in data:
        raise ValueError(f"Binary payload in source: {name}")
    data.decode("utf-8")
    scan(name, data)


def verify_source(path, revision, root=ROOT):
    expected = tree(root, revision)
    count = len(expected)
    algorithm = "sha256" if len(revision) == 64 else "sha1"
    prefix = NAME + "/"
    seen = set()
    with zipfile.ZipFile(path) as archive:
        if archive.comment != revision.encode("ascii"):
            raise ValueError("Source ZIP revision differs from the requested commit")
        for item in archive.infolist():
            member(item.filename, seen)
            if (not item.filename.startswith(prefix) or item.file_size > LIMIT or
                    (item.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError("Unexpected source ZIP layout")
            if item.is_dir():
                continue
            name = item.filename[len(prefix):]
            data = archive.read(item)
            check_text(name, data)
            # Compare Git blob IDs, independent of line endings in the working copy.
            digest = hashlib.new(algorithm, f"blob {len(data)}\0".encode("ascii") + data).hexdigest()
            if digest != expected.pop(name, None):
                raise ValueError(f"Source differs from Git: {name}")
    if expected:
        raise ValueError("Source ZIP omitted committed files")
    return count


def export(path, revision, root=ROOT):
    if path.exists() or path.is_symlink():
        raise FileExistsError("Choose a new source path")
    git("-c", "core.autocrlf=false", "archive", "--format=zip", f"--prefix={NAME}/",
        "-o", path.resolve(), revision, root=root)
    return verify_source(path, revision, root)


def write_checksum(path):
    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_suffix(".zip.sha256").write_bytes(f"{checksum}  {path.name}\n".encode("ascii"))
    print(f"{path.name}: SHA-256 {checksum}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path, help="New output directory")
    group.add_argument("--verify", type=Path, help="Compare an existing source ZIP with HEAD")
    args = parser.parse_args()
    if args.verify:
        revision = git("rev-parse", "HEAD")
        verify_source(args.verify, revision)
    else:
        revision = clean_head()
        if args.output.exists() or args.output.is_symlink():
            parser.error("Choose a new output directory")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
            stage = Path(tmp) / "delivery"
            stage.mkdir()
            export(stage / SOURCE, revision)
            write_checksum(stage / SOURCE)
            stage.rename(args.output)
    print(f"Verified source against Git commit {revision}")


if __name__ == "__main__":
    main()
