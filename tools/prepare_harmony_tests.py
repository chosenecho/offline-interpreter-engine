"""Create a separate, unsigned HarmonyOS test project with no recording permissions."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

from build import ROOT, check_elf
from mobile_notices import FILENAME, render

RUNTIME_LOCK = ROOT / "third_party/mobile-runtime-lock.json"


def replay_runtime(runtime, sdk, abi):
    if runtime is None and sdk is None:
        return {}, None
    if runtime is None or sdk is None:
        raise ValueError("Supply --replay-runtime and --ohos together")
    lock = json.loads(RUNTIME_LOCK.read_text(encoding="utf-8"))
    libraries = {}
    for name in ("libonnxruntime.so", "libc++_shared.so"):
        file = runtime / name
        check_elf(file, abi)
        data = file.read_bytes()
        if hashlib.sha256(data).hexdigest() != lock["librarySha256"][f"ohos/{abi}/{name}"]:
            raise ValueError(f"Unexpected replay runtime: {name}")
        libraries[name] = data
    if hashlib.sha256((sdk / "NOTICE.txt").read_bytes()).hexdigest() != lock["noticeSha256"]["ohos-native.txt"]:
        raise ValueError("Unexpected OpenHarmony native notice")
    return libraries, render("ohos", sdk)


def prepare(binary_dir: Path, output: Path, bundle: str, abi: str, runtime=None, sdk=None) -> None:
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+", bundle):
        raise ValueError("Expected a dotted application bundle name")
    library = binary_dir / "liboi_tests.so"
    check_elf(library, abi)
    dependencies, notices = replay_runtime(runtime, sdk, abi)
    template = ROOT / "harmony/sample"
    validation = ROOT / "harmony/validation"
    if output.resolve().is_relative_to(template.resolve()):
        raise ValueError("Keep the test project outside the sample tree")
    output.mkdir(parents=True, exist_ok=False)
    # Copy only the public project skeleton, without any locally generated signing config.
    for path in ("AppScope/resources/base/media/icon.svg",
                 "entry/src/main/resources/base/element/color.json",
                 "entry/src/main/resources/base/profile/main_pages.json",
                 "hvigor/hvigor-config.json5", "hvigorfile.ts", "oh-package.json5",
                 "entry/hvigorfile.ts", "entry/build-profile.json5", "entry/src/main/ets/EntryAbility.ets"):
        (output / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template / path, output / path)

    def read(name):
        return json.loads((template / name).read_text(encoding="utf-8"))

    def write(name, value):
        (output / name).parent.mkdir(parents=True, exist_ok=True)
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    app = read("AppScope/app.json5")
    app["app"]["bundleName"] = bundle
    write("AppScope/app.json5", app)
    write("AppScope/resources/base/element/string.json",
          {"string": [{"name": "app_name", "value": "Interpreter Tests"}]})
    module = read("entry/src/main/module.json5")
    module["module"].pop("requestPermissions", None)
    write("entry/src/main/module.json5", module)
    write("build-profile.json5", {
        "app": {"signingConfigs": [], "products": [{"name": "default", "targetSdkVersion": "26.0.0",
                "compatibleSdkVersion": "26.0.0", "runtimeOS": "HarmonyOS"}],
                "buildModeSet": [{"name": "debug"}]},
        "modules": [{"name": "entry", "srcPath": "./entry",
                     "targets": [{"name": "default", "applyToProducts": ["default"]}]}]})
    write("entry/oh-package.json5", {"name": "entry", "version": "0.1.0",
          "dependencies": {"liboi_tests.so": "file:./src/main/cpp/types/liboi_tests"}})
    main = output / "entry/src/main"
    (main / "ets/pages").mkdir()
    shutil.copyfile(validation / "Validation.ets", main / "ets/pages/Index.ets")
    enabled = "true" if dependencies else "false"
    (main / "ets/ValidationConfig.ets").write_text(
        f"export const REPLAY_ENABLED: boolean = {enabled};\n", encoding="utf-8")
    shutil.copytree(validation / "types", main / "cpp/types/liboi_tests")
    libs = output / "entry/libs" / abi
    libs.mkdir(parents=True)
    shutil.copyfile(library, libs / library.name)
    for name, data in dependencies.items():
        (libs / name).write_bytes(data)
    if notices:
        raw = main / "resources/rawfile"
        raw.mkdir(parents=True, exist_ok=True)
        (raw / FILENAME).write_bytes(notices)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary_dir", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--bundle", default="org.offlineinterpreter.validation")
    parser.add_argument("--abi", choices=("arm64-v8a", "x86_64"), default="arm64-v8a")
    parser.add_argument("--replay-runtime", type=Path, help="Opt in to PCM replay using pinned OHOS shared libraries")
    parser.add_argument("--ohos", type=Path, help="OpenHarmony native SDK for replay notices")
    args = parser.parse_args()
    prepare(args.binary_dir, args.output, args.bundle, args.abi, args.replay_runtime, args.ohos)
