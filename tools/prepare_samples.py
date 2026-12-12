"""Create isolated consumer projects using only files verified in a local preview ZIP."""
import argparse
import hashlib
from pathlib import Path
import tempfile
import zipfile

from audit_preview import verify_archive


PREFIX = "v0.1.0-alpha/"
AAR = "offline-interpreter-engine-0.1.0-alpha.aar"
HAR = "offline-interpreter.har"


def prepare(package: Path, output: Path, kleidi: bool = False) -> None:
    if output.exists() or output.is_symlink():
        raise FileExistsError("Choose a new output directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with package.open("rb") as stream, tempfile.TemporaryDirectory(dir=output.parent) as work:
        verify_archive(stream)
        root = Path(work) / "consumers"
        android, harmony = root / "android", root / "harmony"
        with zipfile.ZipFile(stream) as z:
            def read(name):
                return z.read(PREFIX + name)

            def write(path, data):
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as f:
                    f.write(data)

            def copytree(src, dest):
                prefix = PREFIX + src + "/"
                for item in z.infolist():
                    if item.filename.startswith(prefix) and not item.is_dir():
                        write(dest / item.filename[len(prefix):], z.read(item))

            settings = read("source/android/settings.gradle").decode("utf-8")
            settings, marker, _ = settings.partition("rootProject.name")
            if not marker:
                raise ValueError("Unknown Android settings template")
            write(android / "settings.gradle",
                  (settings + 'rootProject.name = "InterpreterDemo"\ninclude ":sample"\n').encode())
            build = read("source/android/sample/build.gradle").decode("utf-8")
            build, marker, _ = build.partition("dependencies {")
            if not marker:
                raise ValueError("Unknown Android application template")
            write(android / "sample/build.gradle",
                  (build + f"dependencies {{\n    implementation files('libs/{AAR}')\n}}\n").encode())
            copytree("source/android/sample/src", android / "sample/src")
            write(android / "sample/libs" / AAR, read(AAR))

            copytree("source/harmony/sample", harmony)
            write(harmony / "entry/libs" / HAR, read(("kleidiai/" if kleidi else "") + HAR))
            for path in (android / "sample/src/main/AndroidManifest.xml",
                         android / "sample/src/main/java/org/offlineinterpreter/demo/MainActivity.kt",
                         harmony / "entry/src/main/ets/pages/Index.ets",
                         harmony / "entry/oh-package.json5"):
                if not path.is_file():
                    raise ValueError("Incomplete sample sources")
            for name in ("LICENSE", "REVISION", "native-dependencies.json"):
                write(root / name, read(name))
            notices = read("source/THIRD_PARTY_NOTICES.md").decode("utf-8")
            notices = notices.replace("](android/sdk/build.gradle)", "](third_party/mobile-runtime-lock.json)")
            notices = notices.replace("[the build script](harmony/build_native.ps1)",
                                      "[the runtime lock](third_party/mobile-runtime-lock.json)")
            write(root / "THIRD_PARTY_NOTICES.md", notices.encode())
            copytree("third_party/notices", root / "third_party/notices")
            for name in ("third_party/mobile-runtime-lock.json", "cmake/llama-revision.txt",
                         "models/README.md", "models/manifest.json", "tools/check_models.py",
                         "tools/prepare_models.py", "tools/export_qwen3_asr.py"):
                write(root / name, read("source/" + name))
            variant = "ARM64 KleidiAI" if kleidi else "ARM64 + x86_64"
            pin = read("source/cmake/llama-revision.txt").decode().strip()
            revision = read("REVISION").decode().strip()
            write(root / "README.md", (
                "# 离线同传 SDK 接入示例\n\n"
                f"v0.1.0-alpha · 引擎提交 `{revision}`\n\n"
                "两个工程可以分别构建，无需引擎源码或 Git 检出。仅供本地验证。"
                "先解压到新的短路径目录。首次构建需要预装对应工具，并准备好 Gradle 或 ohpm 依赖缓存。\n\n"
                "- Android ARM64 在 android 目录运行 `gradle :sample:assembleDebug`。"
                "验证环境为 Android SDK 37、Gradle 9.9.3、AGP 9.5.3 和 JBR。\n"
                f"- HarmonyOS {variant} 在 harmony 目录运行 `ohpm install`，再执行 "
                "`devecocli build --modules entry`。验证环境为 DevEco Studio 和 SDK 26.0.0。"
                "在设备安装前请自行配置调试签名。仅在确认支持 dotprod、FP16、i8mm 和 BF16 的设备上使用优化版。\n\n"
                "## 准备输入\n\n"
                "按[模型说明](models/README.md)准备数据。已有模型时，可在本目录执行 "
                "`python -B tools/check_models.py out/models --tts`。仅字幕模式去掉 `--tts`。"
                "将通过校验的模型按原目录结构放入应用私有目录 files/models。"
                "外部回放使用 files/input.pcm，开启本人过滤时另需 files/self.pcm。"
                "两者均为 16 kHz 单声道小端 PCM16，声纹样本为 1 至 30 秒。"
                "外部回放统计合成音频采样点，不自动播放。麦克风听译请连接耳机并授权录音。\n\n"
                "只有从原始权重导出 ASR 时才需要另备 "
                f"[llama.cpp](https://github.com/ggml-org/llama.cpp/tree/{pin}) 的 `{pin}` 提交。\n\n"
                "示例不含模型、音频和签名。保留 [MIT 许可证](LICENSE) 和"
                "[第三方声明](THIRD_PARTY_NOTICES.md)。\n"
            ).encode())
            hashes = "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(root).as_posix()}\n"
                             for f in sorted(root.rglob("*")) if f.is_file())
            write(root / "SHA256SUMS", hashes.encode())
        root.rename(output)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("preview", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--kleidi", action="store_true", help="Select the optional optimized ARM64 HarmonyOS HAR")
    args = cli.parse_args()
    prepare(args.preview, args.output, args.kleidi)
    print(args.output.resolve())
