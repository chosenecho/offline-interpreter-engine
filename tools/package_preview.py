"""Build a local Windows preview from a clean engine commit and existing Release outputs."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

from build import ROOT, TARGETS, check_elf
from audit_preview import verify_archive, verify_directory
from prepare_samples import prepare
import mobile_notices

ABI = "arm64-v8a"
VERSION = "0.1.0-alpha"
NAME = "offline-interpreter-engine"
ANDROID = ROOT / "android/build/packages" / ABI
AAR = ANDROID / f"{NAME}-{VERSION}.aar"
APK = ANDROID / "sample-release-unsigned.apk"
HAR = ROOT / "harmony/build/offline-interpreter.har"
HAP = ROOT / "harmony/sample/entry/build/default/outputs/default/entry-default-unsigned.hap"
SYSTEM_LIBS = {
    "android": {"libc.so", "libm.so", "libdl.so", "liblog.so"},
    "ohos": {"libc.so", "libace_napi.z.so", "libohaudio.so"},
}


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args]).decode().strip()


def verify_runtime_lock(lock, sdk, notices, pin, ndk, ohos):
    if (pin, ndk, ohos) != (lock["llamaCommit"], lock["ndk"], lock["ohosNative"]):
        raise ValueError("Toolchain or llama.cpp revision differs from the release lock")
    if {p.name for p in notices.iterdir()} != set(lock["noticeSha256"]):
        raise ValueError("Notice set differs from the release lock")
    for name, checksum in lock["noticeSha256"].items():
        if digest(notices / name) != checksum:
            raise ValueError(f"Third-party notice mismatch: {name}")
    for name, checksum in lock["librarySha256"].items():
        if sdk.get(name, {}).get("sha256") != checksum:
            raise ValueError(f"Runtime binary mismatch: {name}")


def verify_lib(data, abi, name):
    machine = {ABI: 183, "x86_64": 62}[abi]
    if data[:6] != b"\x7fELF\x02\x01" or int.from_bytes(data[18:20], "little") != machine:
        raise ValueError(f"Wrong ABI for {name}: expected {abi}")


def inspect_elf(tool, path, platform, available):
    output = subprocess.check_output([tool, "-d", path], text=True)
    dependencies = sorted(re.findall(r"\(NEEDED\)[^\n]*?\[([^\]]+)\]", output))
    if not dependencies or output.count("(NEEDED)") != len(dependencies):
        raise ValueError(f"Could not read shared dependencies of {path.name}")
    missing = set(dependencies) - SYSTEM_LIBS[platform] - available
    if missing:
        raise ValueError(f"{platform}/{path.name} has unaccounted dependencies: {sorted(missing)}")
    return {"sha256": digest(path), "needed": dependencies}


def verify_packages(tool, tmp, kleidi_har=None, kleidi_hap=None):
    records = {}

    def inspect_pair(platform, abi, name, sdk, app, available, prefix=""):
        verify_lib(sdk, abi, name)
        if sdk != app:
            raise ValueError(f"{platform}/{abi}/{name} differs between SDK and sample")
        path = tmp / name
        path.write_bytes(sdk)
        records[f"{prefix}{platform}/{abi}/{name}"] = inspect_elf(tool, path, platform, available)

    with zipfile.ZipFile(AAR) as aar, zipfile.ZipFile(APK) as apk:
        with zipfile.ZipFile(io.BytesIO(aar.read("classes.jar"))) as classes:
            for name in ("Interpreter", "Microphone"):
                classes.getinfo(f"org/offlineinterpreter/{name}.class")
        libs = {"liboffline_interpreter_jni.so", "libonnxruntime.so"}
        for package, prefix in ((aar, "jni"), (apk, "lib")):
            if sorted(n for n in package.namelist() if n.endswith(".so")) != sorted(f"{prefix}/{ABI}/{n}" for n in libs):
                raise ValueError("Unexpected Android library set")
        for name in sorted(libs):
            inspect_pair("android", ABI, name, aar.read(f"jni/{ABI}/{name}"),
                         apk.read(f"lib/{ABI}/{name}"), libs)
    pairs = [(HAR, HAP, (ABI, "x86_64"), "")]
    if bool(kleidi_har) != bool(kleidi_hap):
        raise ValueError("Provide both a KleidiAI HAR and its consuming HAP")
    if kleidi_har:
        pairs.append((kleidi_har, kleidi_hap, (ABI,), "kleidiai/"))
    for library, sample, abis, prefix in pairs:
        with tarfile.open(library) as har, zipfile.ZipFile(sample) as hap:
            meta = json.load(har.extractfile("package/oh-package.json5"))
            if (meta["name"], meta["version"]) != (NAME, VERSION):
                raise ValueError("Unexpected HarmonyOS package identity")
            har.getmember("package/Index.ets")
            libs = {"liboffline_ai_napi.so", "libonnxruntime.so", "libc++_shared.so"}
            expected = sorted(f"libs/{abi}/{n}" for abi in abis for n in libs)
            if (sorted(n for n in hap.namelist() if n.endswith(".so")) != expected or
                    sorted(n for n in har.getnames() if n.endswith(".so")) != ["package/" + n for n in expected]):
                raise ValueError("Unexpected HarmonyOS library set")
            for abi in abis:
                for name in sorted(libs):
                    sdk = har.extractfile(f"package/libs/{abi}/{name}").read()
                    if name == "liboffline_ai_napi.so" and abi == ABI:
                        markers = (b"qwen3-asr-kleidiai", b"llama-cpp-kleidiai", b"kleidiai.cpp")
                        if any((marker in sdk) != bool(prefix) for marker in markers):
                            raise ValueError("Mismatched ARM64 CPU backend")
                    inspect_pair("ohos", abi, name, sdk, hap.read(f"libs/{abi}/{name}"), libs, prefix)
                    if prefix and name != "liboffline_ai_napi.so":
                        key = f"ohos/{abi}/{name}"
                        if records[prefix + key] != records[key]:
                            raise ValueError(f"Runtime differs between CPU configurations: {key}")
    return records


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def assemble(args, stage):
    readelf = args.ohos / "llvm/bin/llvm-readelf.exe"
    for platform, sdk_root, files in (("android", args.ndk, (AAR, APK)),
                                      ("ohos", args.ohos, (HAR, HAP, args.kleidi_har, args.kleidi_hap))):
        expected = mobile_notices.render(platform, sdk_root)
        for artifact in files:
            if artifact:
                mobile_notices.verify(platform, expected, artifact)
    with tempfile.TemporaryDirectory(dir=stage.parent) as tmp:
        sdk = verify_packages(readelf, Path(tmp), args.kleidi_har, args.kleidi_hap)
    if args.kleidi_har:
        # The consuming HAP may be locally signed. Never put it into the archive.
        folder = stage / "kleidiai"
        folder.mkdir()
        shutil.copyfile(args.kleidi_har, folder / HAR.name)
    # git archive honors the developer's CRLF conversion settings, even for
    # locked notice files. Keep the repository's bytes on every host.
    git("-c", "core.autocrlf=false", "archive", "--format=zip", f"--prefix={NAME}/",
        "-o", stage / "source.zip", "HEAD")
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
    lock = json.loads((stage / "source/third_party/mobile-runtime-lock.json").read_text(encoding="utf-8"))
    ndk = (args.ndk / "source.properties").read_text(encoding="utf-8")
    revision = re.search(r"(?m)^Pkg\.Revision\s*=\s*(\S+)", ndk)
    ohos = json.loads((args.ohos / "oh-uni-package.json").read_text(encoding="utf-8"))
    pin = (stage / "source/cmake/llama-revision.txt").read_text().strip()
    verify_runtime_lock(lock, sdk, stage / "third_party/notices", pin,
                        revision[1] if revision else "", ohos["version"])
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
        for name in (lib, "libc++_shared.so"):
            (stage / "ohos" / ABI / name).write_bytes(har.extractfile(f"package/libs/{ABI}/{name}").read())
    cli = {}
    for platform in SYSTEM_LIBS:
        folder = stage / platform / ABI
        available = {p.name for p in folder.glob("*.so")}
        for path in sorted(folder.iterdir()):
            key = path.relative_to(stage).as_posix()
            cli[key] = inspect_elf(readelf, path, platform, available)
            if path.suffix == ".so" and cli[key] != sdk[key]:
                raise ValueError(f"CLI and SDK runtimes differ: {key}")
    validation = stage / "validation/ohos" / ABI / "liboi_tests.so"
    validation.parent.mkdir(parents=True)
    raw = args.native / "ohos" / ABI / "Release" / validation.name
    check_elf(raw, ABI)
    subprocess.run([args.ohos / "llvm/bin/llvm-strip.exe", "--strip-all", "-o", validation, raw], check=True)
    check_elf(validation, ABI)
    test_module = inspect_elf(readelf, validation, "ohos", set())
    inventory = {"sdkAndSample": sdk, "cli": cli, "runtimeLock": lock,
                 "validation": {validation.relative_to(stage).as_posix(): test_module},
                 "systemLibraries": {key: sorted(value) for key, value in SYSTEM_LIBS.items()}}
    (stage / "native-dependencies.json").write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
    (stage / "samples").mkdir()
    for sample in (HAP, APK):
        shutil.copy2(sample, stage / "samples")
    checks = [f"{digest(f)}  {f.relative_to(stage).as_posix()}\n"
              for f in sorted(stage.rglob("*")) if f.is_file()]
    (stage / "SHA256SUMS").write_bytes("".join(checks).encode("utf-8"))


def write_archive(folder, archive, *, samples=False):
    """Write stable paths, modes and timestamps, and verify the exact bytes to be handed off."""
    count = verify_directory(folder)
    prefix = "offline-interpreter-samples" if samples else f"v{VERSION}"
    executables = {f"{platform}/{ABI}/{tool}" for platform in SYSTEM_LIBS for tool in TARGETS}
    with zipfile.ZipFile(archive, "x") as z:
        for file in sorted(folder.rglob("*"), key=lambda f: f.relative_to(folder).as_posix()):
            if not file.is_file():
                continue
            key = file.relative_to(folder).as_posix()
            info = zipfile.ZipInfo(f"{prefix}/{key}")
            info.create_system = 3
            info.external_attr = (0o100755 if key in executables else 0o100644) << 16
            z.writestr(info, file.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    if verify_archive(archive, samples=samples) != count:
        raise ValueError("Archived file count differs from verified input")
    checksum = digest(archive)
    archive.with_suffix(".zip.sha256").write_bytes(f"{checksum}  {archive.name}\n".encode("ascii"))
    print(f"{archive.name}: {count} files verified, SHA-256 {checksum}")


def write_delivery(stage, delivery):
    delivery.mkdir()
    engine = delivery / f"{NAME}-v{VERSION}.zip"
    write_archive(stage, engine)
    # Generate consumers from the sealed archive, never from the working tree.
    consumers = stage.parent / "consumers"
    prepare(engine, consumers)
    write_archive(consumers, delivery / f"offline-interpreter-samples-v{VERSION}.zip", samples=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", action="store_true",
                        help="Emit verified SDK and consumer ZIPs and SHA-256 files instead of an unpacked tree")
    parser.add_argument("--kleidi-har", type=Path, help="Optional ARM64 KleidiAI HAR")
    parser.add_argument("--kleidi-hap", type=Path, help="Matching application for verification only")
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
        if args.archives:
            delivery = Path(tmp) / "delivery"
            write_delivery(stage, delivery)
            delivery.rename(output)
        else:
            verify_directory(stage)
            stage.rename(output)
    print(output)


if __name__ == "__main__":
    main()
