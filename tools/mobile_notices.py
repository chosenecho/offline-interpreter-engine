"""Carry the engine license and platform-specific notices through SDK and app builds."""
import argparse
from pathlib import Path
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILENAME = "offline_interpreter_notices.txt"
COMMON = ("llama.cpp.txt", "jsonhpp.txt", "ggllm.txt", "yarn.txt", "onnxruntime.txt")
EXTRAS = {
    "android": ("kleidiai-Apache-2.0.txt", "kleidiai-BSD-3-Clause.txt",
                "ort-android-1.22.0.txt", "kotlin-2.2.10-LICENSE.txt",
                "kotlin-2.2.10-NOTICE.txt", "annotations-13.0.txt"),
    "ohos": ("ort-ohos-1.16.3.txt", "kleidiai-Apache-2.0.txt", "kleidiai-BSD-3-Clause.txt"),
}
TOOLCHAIN = {
    "android": ("NOTICE", "NOTICE.toolchain"),
    "ohos": ("NOTICE.txt",),
}
SCOPE = {
    "android": "Optional Arm KleidiAI 1.32.0 kai sources use Apache-2.0. Copyright 2024-2026 Arm Limited "
               "and/or its affiliates, copyright 2026 Fujitsu Limited, copyright 2026 Meta Platforms, "
               "Inc. and affiliates. The BSD template is included for reference. "
               "ONNX Runtime Android 1.22.0. The sample also uses Kotlin stdlib 2.2.10 "
               "and JetBrains annotations 13.0. Hosts supply their own Kotlin runtime.",
    "ohos": "ONNX Runtime HarmonyOS 1.16.3. For builds with optional Arm KleidiAI 1.32.0 "
            "the kai sources use Apache-2.0. Copyright 2024-2026 Arm Limited and/or its "
            "affiliates, copyright 2026 Fujitsu Limited, copyright 2026 Meta Platforms, "
            "Inc. and affiliates. The BSD template is included for reference.",
}
MEMBERS = {
    ".aar": ("android", "assets/" + FILENAME),
    ".apk": ("android", "assets/" + FILENAME),
    ".har": ("ohos", "package/src/main/resources/rawfile/" + FILENAME),
    ".hap": ("ohos", "resources/rawfile/" + FILENAME),
}


def render(platform: str, sdk: Path) -> bytes:
    pin = (ROOT / "cmake/llama-revision.txt").read_text(encoding="ascii").strip()
    blocks = [
        b"offline-interpreter-engine\nLicense and third-party notices",
        f"llama.cpp / GGML {pin}\n{SCOPE[platform]}".encode(),
        b"The upstream and toolchain notices cover multiple configurations. "
        b"Some entries apply only to the corresponding tools or optional components. "
        b"Model weights and recordings are supplied separately.",
    ]
    files = [ROOT / "LICENSE"]
    files.extend(ROOT / "third_party/notices" / n for n in COMMON + EXTRAS[platform])
    files.extend(sdk / n for n in TOOLCHAIN[platform])
    for path in files:
        data = path.read_bytes()
        if not data.strip():
            raise ValueError(f"Empty license file: {path.name}")
        # Keep native SDK notices byte-for-byte. Normalize Git checkout EOLs.
        if path.parent != sdk:
            data = data.replace(b"\r\n", b"\n")
        blocks.append(b"========== " + path.name.encode() + b" ==========\n" + data)
    return b"\n\n".join(blocks)


def verify(platform: str, expected: bytes, artifact: Path) -> None:
    target, member = MEMBERS[artifact.suffix.lower()]
    if platform != target:
        raise ValueError(f"Wrong platform for {artifact.name}")
    if artifact.suffix.lower() == ".har":
        with tarfile.open(artifact) as package:
            entries = [e for e in package if e.name == member]
            if len(entries) != 1 or not entries[0].isfile() or entries[0].size != len(expected):
                raise ValueError(f"Missing or invalid notice in {artifact.name}")
            actual = package.extractfile(entries[0]).read()
    else:
        with zipfile.ZipFile(artifact) as package:
            if package.namelist().count(member) != 1 or package.getinfo(member).file_size != len(expected):
                raise ValueError(f"Missing or invalid notice in {artifact.name}")
            actual = package.read(member)
    if actual != expected:
        raise ValueError(f"Notice contents differ in {artifact.name}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("platform", choices=TOOLCHAIN)
    p.add_argument("sdk", type=Path, help="Android NDK root or OpenHarmony native SDK root")
    dest = p.add_mutually_exclusive_group(required=True)
    dest.add_argument("--output-dir", type=Path)
    dest.add_argument("--verify", nargs="+", type=Path)
    args = p.parse_args()
    text = render(args.platform, args.sdk)
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / FILENAME).write_bytes(text)
    else:
        for package in args.verify:
            verify(args.platform, text, package)
            print(f"Verified notices in {package.name}")
