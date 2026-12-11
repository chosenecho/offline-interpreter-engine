"""Build a local Windows preview from a clean engine commit and existing Release outputs."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

from build import ROOT, TARGETS, check_elf

ABI = "arm64-v8a"
VERSION = "0.1.0-alpha"
NAME = "offline-interpreter-engine"
ANDROID = ROOT / "android/build/packages" / ABI
AAR = ANDROID / f"{NAME}-{VERSION}.aar"
APK = ANDROID / "sample-debug.apk"
HAR = ROOT / "harmony/build/offline-interpreter.har"
HAP = ROOT / "harmony/sample/entry/build/default/outputs/default/entry-default-unsigned.hap"


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args]).decode().strip()


def verify_lib(data, abi, name):
    machine = {ABI: 183, "x86_64": 62}[abi]
    if data[:6] != b"\x7fELF\x02\x01" or int.from_bytes(data[18:20], "little") != machine:
        raise ValueError(f"Wrong ABI for {name}: expected {abi}")


def verify_packages():
    with zipfile.ZipFile(AAR) as aar, zipfile.ZipFile(APK) as apk:
        with zipfile.ZipFile(io.BytesIO(aar.read("classes.jar"))) as classes:
            for name in ("Interpreter", "Microphone"):
                classes.getinfo(f"org/offlineinterpreter/{name}.class")
        for name in ("liboffline_interpreter_jni.so", "libonnxruntime.so"):
            verify_lib(aar.read(f"jni/{ABI}/{name}"), ABI, name)
            verify_lib(apk.read(f"lib/{ABI}/{name}"), ABI, name)
    with tarfile.open(HAR) as har, zipfile.ZipFile(HAP) as hap:
        meta = json.load(har.extractfile("package/oh-package.json5"))
        if (meta["name"], meta["version"]) != (NAME, VERSION):
            raise ValueError("Unexpected HarmonyOS package identity")
        har.getmember("package/Index.ets")
        for abi in (ABI, "x86_64"):
            for name in ("liboffline_ai_napi.so", "libonnxruntime.so", "libc++_shared.so"):
                verify_lib(har.extractfile(f"package/libs/{abi}/{name}").read(), abi, name)
                verify_lib(hap.read(f"libs/{abi}/{name}"), abi, name)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def assemble(args, stage):
    verify_packages()
    git("archive", "--format=zip", f"--prefix={NAME}/", "-o", stage / "source.zip", "HEAD")
    (stage / "REVISION").write_text(git("rev-parse", "HEAD") + "\n", encoding="ascii")
    for file in (AAR, HAR, ROOT / "LICENSE"):
        shutil.copy2(file, stage)
    with zipfile.ZipFile(stage / "source.zip") as archive:
        archive.extractall(stage)
    (stage / NAME).rename(stage / "source")
    for name in ("START_HERE.md", "THIRD_PARTY_NOTICES.md"):
        text = (stage / "source" / name).read_text(encoding="utf-8")
        (stage / name).write_text(text.replace("](", "](source/").replace("](source/https:", "](https:"),
                                  encoding="utf-8")
    shutil.copytree(stage / "source/third_party/notices", stage / "third_party/notices")
    for src, name in ((args.ndk / "NOTICE", "ndk.txt"), (args.ndk / "NOTICE.toolchain", "ndk-toolchain.txt"),
                      (args.ohos / "NOTICE.txt", "ohos-native.txt")):
        shutil.copy2(src, stage / "third_party/notices" / name)
    for platform, tool in [("android", args.ndk / "toolchains/llvm/prebuilt/windows-x86_64/bin/llvm-strip.exe"),
                           ("ohos", args.ohos / "llvm/bin/llvm-strip.exe")]:
        directory = stage / platform / ABI
        directory.mkdir(parents=True)
        for target in TARGETS:
            binary = args.native / platform / ABI / "Release" / target
            check_elf(binary, ABI)
            subprocess.run([tool, "--strip-unneeded", "-o", directory / target, binary], check=True)
            check_elf(directory / target, ABI)
    with zipfile.ZipFile(AAR) as aar, tarfile.open(HAR) as har:
        lib = "libonnxruntime.so"
        (stage / "android" / ABI / lib).write_bytes(aar.read(f"jni/{ABI}/{lib}"))
        (stage / "ohos" / ABI / lib).write_bytes(har.extractfile(f"package/libs/{ABI}/{lib}").read())
    (stage / "samples").mkdir()
    for sample in (HAP, APK):
        shutil.copy2(sample, stage / "samples")
    checks = [f"{digest(f)}  {f.relative_to(stage).as_posix()}\n"
              for f in sorted(stage.rglob("*")) if f.is_file()]
    (stage / "SHA256SUMS").write_bytes("".join(checks).encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("ndk", "ohos", "native", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if Path(git("rev-parse", "--show-toplevel")).resolve() != ROOT or git("status", "--porcelain"):
        parser.error("Run from a clean standalone engine checkout")
    output = args.output.resolve()
    if output.exists():
        parser.error("Choose a new output directory")
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "preview"
        stage.mkdir()
        assemble(args, stage)
        stage.rename(output)
    print(output)


if __name__ == "__main__":
    main()
