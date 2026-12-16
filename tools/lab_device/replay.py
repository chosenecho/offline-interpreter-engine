"""Real-time, no-TTS, traced OHOS CLI replay of the two synthetic lab inputs."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build import check_elf
from check_models import MANIFEST, select_files, verify
from calibrate import STEMS, read, sha

# Only transfer the two known synthetic fixtures.
FIXTURE_HASHES = {
    "01_single_speaker_talk.pcm": "8596e51a3d394736563a7f9de4146c30aa66b453f23688faac2c240d228387a6",
    "02_two_speaker_dialog.pcm": "16ade3a88c0bc3250f0e826e98feaf3d3c4306e15141d9ee739591e91c9b889d",
}


def run(args):
    prefix = [args.hdc, "-t", args.serial]

    def call(*cmd):
        return subprocess.check_output([*prefix, *cmd], timeout=600, stderr=subprocess.STDOUT).decode(
            "utf8", "replace").strip()

    def shell(command):
        output = call("shell", command + "; echo OI_EXIT=$?")
        if not output.endswith("OI_EXIT=0"):
            raise RuntimeError(output[-400:])
        return output[:-9].strip()

    model = shell("param get const.product.marketname")
    if "mate 80 pro" != model.lower().removeprefix("huawei "):
        raise RuntimeError(f"Unexpected device {model!r}")
    stage = {"interpreter_probe": args.probe, "libonnxruntime.so": args.runtime,
             "libc++_shared.so": args.runtime.with_name("libc++_shared.so")}
    for path in stage.values():
        check_elf(path, "arm64-v8a")
    for item in select_files(args.models, read(MANIFEST)["files"]):
        if item["required"]:
            if not re.fullmatch(r"[\w-]+/[\w][\w.-]*", item["path"], re.ASCII):
                raise ValueError("Unexpected model path")
            path = args.models / item["path"]
            verify(path, item)
            stage["models/" + item["path"]] = path
    for stem in STEMS:
        stage[stem + ".pcm"] = Path("out/fixtures") / (stem + ".pcm")
    hashes = {k: sha(v) for k, v in stage.items()}
    if any(hashes[name] != digest for name, digest in FIXTURE_HASHES.items()):
        raise ValueError("Unrecognized synthetic fixture")
    args.out.mkdir(parents=True, exist_ok=False)
    remote = "/data/local/tmp/oi-lab-" + uuid.uuid4().hex
    (args.out / "stage.json").write_text(json.dumps(dict(device=model, remote=remote, hashes=hashes)))
    shell(f"mkdir -m 700 {remote}")
    try:
        dirs = sorted({k.split("/")[1] for k in stage if k.startswith("models/")})
        shell(f"cd {remote} && mkdir -p " + " ".join("models/" + d for d in dirs))
        for name, path in stage.items():
            call("file", "send", path, remote + "/" + name)
            if shell(f"sha256sum {remote}/{name}").split()[0] != hashes[name]:
                raise ValueError(f"Transfer failed for {name}")
        shell(f"chmod 700 {remote}/interpreter_probe")
        for stem in STEMS:
            folder = args.out / stem
            folder.mkdir()
            cmd = (f"cd {remote} && LD_LIBRARY_PATH={remote} OI_LAB_TRACE=1 ./interpreter_probe "
                   f"--models models --input {stem}.pcm --target zh --preset BALANCED "
                   f"--output {stem}.json 2>probe.log")
            try:
                shell(cmd)
            finally:
                call("file", "recv", remote + "/probe.log", folder / "probe.log")
            metrics = folder / "metrics.json"
            call("file", "recv", f"{remote}/{stem}.json", metrics)
            if sha(metrics) != shell(f"sha256sum {remote}/{stem}.json").split()[0] or not read(metrics).get("labTrace"):
                raise ValueError("Corrupt or untraced metrics")
            req = dict(command=cmd, syntheticSample=stem, targetLang="zh", requestedVadPreset="BALANCED",
                       enableTts=False, pcmSha256=hashes[stem + ".pcm"], metricsSha256=sha(metrics),
                       probeSha256=hashes["interpreter_probe"])
            (folder / "request.json").write_text(json.dumps(req))
    finally:
        shell(f"rm -rf {remote} && test ! -e {remote}")
        (args.out / "cleanup.ok").write_text(remote)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hdc", default="hdc")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--probe", type=Path, default=Path("out/lab_device/ohos/arm64-v8a/Release/interpreter_probe"))
    parser.add_argument("--models", type=Path, default=Path("out/models"))
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args())
