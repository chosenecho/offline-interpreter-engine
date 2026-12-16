"""Standalone Hy-MT3 CPU/ROCm comparison using the worker's llama-server."""
import hashlib
import json
from pathlib import Path
import re
import secrets
import socket
from statistics import median
import subprocess
import time
import urllib.request

LAB = Path("/opt/interpreter-lab")
MODEL = LAB / "models/hy-mt3-1.8b/Hy-MT3-1.8B-Q4_K_M.gguf"
SETTINGS = dict(temperature=0, seed=42, n_predict=192, repeat_penalty=1.05,
                repeat_last_n=64, cache_prompt=False, stream=False)
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def run(mode, samples):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    key = secrets.token_hex(24)
    url = f"http://127.0.0.1:{port}/"

    def request(endpoint, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url + endpoint, data, {
            "Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with HTTP.open(req, timeout=25) as response:
            return json.load(response)

    cmd = ["llama-server", "-m", str(MODEL), "-np", "1", "-c", "512", "-t", "2",
           "-tb", "4", "--host", "127.0.0.1", "--port", str(port), "--no-ui", "-lv", "4"]
    cmd += ["-ngl", "99"] if mode == "gpu" else ["-ngl", "0", "--device", "none"]
    log = Path(mode + ".log")
    with log.open("w") as out:
        start = time.perf_counter()
        proc = subprocess.Popen(cmd + ["--api-key", key], stdout=out, stderr=out)
        try:
            while proc.poll() is None and time.perf_counter() - start < 60:
                try:
                    if request("health")["status"] == "ok":
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError(log.read_text()[-1600:])
            startup_ms = (time.perf_counter() - start) * 1000
            rows = []
            for i, source in enumerate(samples[:1] + samples * 3):
                prompt = ("<｜hy_begin▁of▁sentence｜><｜hy_User｜>将以下文本翻译为中文，"
                          "注意只需要输出翻译后的结果，不要额外解释：\n\n" + source + "<｜hy_Assistant｜>")
                tokens = request("tokenize", dict(content=prompt, add_special=False,
                                                  parse_special=True))["tokens"]
                begin = time.perf_counter()
                result = request("completion", dict(prompt=tokens, **SETTINGS))
                elapsed = (time.perf_counter() - begin) * 1000
                if not result["content"].strip() or result.get("truncated") or result.get("stop_type") == "limit":
                    raise ValueError(result)
                if i:
                    rows.append(dict(source=source, text=result["content"], tokens=tokens,
                                     wall_ms=elapsed, timings=result["timings"]))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    evidence = [line for line in log.read_text().splitlines()
                if re.search("offloaded|model buffer size|RX 7800|build: ", line)]
    print(mode, evidence)
    return dict(cmd=cmd, startup_ms=startup_ms, rows=rows, evidence=evidence,
                median_ms=median(r["wall_ms"] for r in rows),
                total_ms=sum(r["wall_ms"] for r in rows))


def main():
    samples = []
    for name in ("01_single_speaker_talk", "02_two_speaker_dialog"):
        ref = json.loads((LAB / f"fixtures/{name}.ref.json").read_text())
        samples.extend(s["text"].strip() for s in ref["sentences"])
    with MODEL.open("rb") as model:
        sha = hashlib.file_digest(model, "sha256").hexdigest()
    cpu = run("cpu", samples)
    gpu = run("gpu", samples)
    pairs = list(zip(cpu["rows"], gpu["rows"], strict=True))
    if any(c["tokens"] != g["tokens"] for c, g in pairs):
        raise RuntimeError("Prompt tokens differ")
    summary = dict(pairs=len(pairs), exact=sum(c["text"] == g["text"] for c, g in pairs),
                   speedup=cpu["total_ms"] / gpu["total_ms"])
    for name, data in (("cpu", cpu), ("gpu", gpu)):
        summary[name] = {k: data[k] for k in ("median_ms", "total_ms", "startup_ms")}
        summary[name]["stable_sources"] = sum(
            len({r["text"] for r in data["rows"] if r["source"] == s}) == 1 for s in samples)
    report = dict(summary=summary, sha256=sha, settings=SETTINGS, cpu=cpu, gpu=gpu)
    Path("comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(summary))
    pattern = r"offloaded [1-9]\d*/\d+ layers"
    if re.search(pattern, str(cpu["evidence"])) or not re.search(pattern, str(gpu["evidence"])):
        raise RuntimeError("Unverified offload")


if __name__ == "__main__":
    main()
