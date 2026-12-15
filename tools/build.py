"""Build and inspect native tests and the replay CLI. No dependency downloads."""
import argparse
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TESTS = ("test_native_core", "test_core_logic", "test_property_suite", "test_sdk")
TARGETS = ("interpreter_probe", "pcm_example", "test_replay_sdk", *TESTS)


def check_elf(path, abi):
    with path.open("rb") as binary:
        header = binary.read(20)
    machine = {"arm64-v8a": 183, "x86_64": 62}[abi]
    if header[:6] != b"\x7fELF\x02\x01" or int.from_bytes(header[18:20], "little") != machine:
        raise RuntimeError(f"Expected little-endian ELF64 {abi}: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=["ohos", "android"])
    parser.add_argument("--llama", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sdk", type=Path, required=True, help="OpenHarmony native directory or Android NDK")
    parser.add_argument("--config", choices=["Debug", "Release"], default="Release")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--abi", choices=["arm64-v8a", "x86_64"], default="arm64-v8a")
    parser.add_argument("--kleidi", action="store_true",
                        help="Build the arm64 KleidiAI CPU backend from the pinned local source")
    parser.add_argument("--kleidi-source", type=Path,
                        help="Clean local KleidiAI checkout used with --kleidi")
    args = parser.parse_args()
    if (args.kleidi or args.kleidi_source) and (args.platform != "android" or args.abi != "arm64-v8a"):
        parser.error("KleidiAI requires android --abi arm64-v8a")
    if args.kleidi != bool(args.kleidi_source):
        parser.error("use --kleidi and --kleidi-source together")
    sdk = args.sdk.resolve(strict=True)
    out = args.out.resolve() / args.platform / args.abi / args.config
    cmake = "cmake"
    if args.platform == "ohos":
        tools = sdk / "build-tools/cmake/bin"
        suffix = ".exe" if os.name == "nt" else ""
        cmake = str(tools / ("cmake" + suffix))
        options = [f"-DCMAKE_MAKE_PROGRAM={tools / ('ninja' + suffix)}",
                   f"-DCMAKE_TOOLCHAIN_FILE={sdk / 'build/cmake/ohos.toolchain.cmake'}",
                   f"-DOHOS_ARCH={args.abi}", "-DOHOS_STL=c++_static",
                   "-DCMAKE_C_FLAGS=-D_GNU_SOURCE", "-DCMAKE_CXX_FLAGS=-D_GNU_SOURCE"]
    else:
        options = [f"-DCMAKE_TOOLCHAIN_FILE={sdk / 'build/cmake/android.toolchain.cmake'}",
                   f"-DANDROID_ABI={args.abi}", "-DANDROID_PLATFORM=android-31", "-DANDROID_STL=c++_static"]
        if args.kleidi:
            # Never reuse architecture flags or binaries from a generic CMake build.
            out = out.with_name(args.config + "-kleidi")
            source = args.kleidi_source.resolve()
            if not (source / "kai").is_dir():
                parser.error("--kleidi-source must contain kai/")
            options += ["-DGGML_CPU_KLEIDIAI=ON",
                        f"-DFETCHCONTENT_SOURCE_DIR_KLEIDIAI={source}",
                        "-DCMAKE_C_FLAGS=-O3 -march=armv8.2-a+dotprod+fp16+i8mm+bf16 -D_GNU_SOURCE",
                        "-DCMAKE_CXX_FLAGS=-O3 -march=armv8.2-a+dotprod+fp16+i8mm+bf16 -D_GNU_SOURCE"]
    subprocess.run([cmake, "-G", "Ninja", "-S", ROOT, "-B", out, *options,
                    f"-DCMAKE_BUILD_TYPE={args.config}", f"-DLLAMA_CPP_DIR={args.llama.resolve()}",
                    "-DENABLE_LLAMA_CPP=ON", "-DOFFLINE_AI_BUILD_TESTS=ON", "-DOFFLINE_AI_BUILD_CLI=ON"],
                   check=True)
    targets = list(TARGETS)
    if args.platform == "android":
        targets.append("offline_interpreter_jni")
        if args.abi == "arm64-v8a" and not args.kleidi:
            targets.append("offline_arm_probe")
    else:
        targets.append("oi_tests")
    subprocess.run([cmake, "--build", out, "--parallel", str(args.jobs), "--target", *targets], check=True)
    for target in targets:
        name = f"lib{target}.so" if target in ("offline_interpreter_jni", "offline_arm_probe", "oi_tests") else target
        if target == "offline_interpreter_jni" and args.kleidi:
            name = "liboffline_interpreter_kleidi.so"
        check_elf(out / name, args.abi)
    print(json.dumps(dict(platform=args.platform, configuration=args.config, arch=args.abi,
                          linked=targets, output=str(out))))


if __name__ == "__main__":
    main()
