"""Check fetched job evidence independently from the worker summary."""
import json
from pathlib import Path
import sys


def verify(folder):
    report = json.loads((folder / "comparison.json").read_text(encoding="utf8"))
    root = Path(__file__).resolve().parents[2]
    manifest = json.loads((root / "models/manifest.json").read_text(encoding="utf8"))
    model = next(f for f in manifest["files"] if f["path"].endswith("Hy-MT3-1.8B-Q4_K_M.gguf"))
    if report["sha256"] != model["sha256"]:
        raise ValueError("Model mismatch")
    for mode, layers in (("cpu", 0), ("gpu", 33)):
        log = (folder / (mode + ".log")).read_text(encoding="utf8")
        if f"offloaded {layers}/33 layers to GPU" not in log:
            raise ValueError(mode + " layer mismatch")
        if mode == "gpu" and ("ROCm0 model buffer size" not in log or "RX 7800 XT" not in log):
            raise ValueError("ROCm buffers missing")
        rows = report[mode]["rows"]
        if len(rows) != 33 or len({row["source"] for row in rows}) != 11:
            raise ValueError("Unexpected fixture count")
        for row in rows:
            timing = row["timings"]
            if timing["cache_n"] or timing["prompt_n"] != len(row["tokens"]):
                raise ValueError("Prompt reuse or truncation")
        if rows[:11] and [r["text"] for r in rows[:11]] * 3 != [r["text"] for r in rows]:
            raise ValueError(mode + " unstable")
    cpu, gpu = report["cpu"]["rows"], report["gpu"]["rows"]
    if any(a["tokens"] != b["tokens"] for a, b in zip(cpu, gpu)):
        raise ValueError("Different input tokens")
    exact = sum(a["text"] == b["text"] for a, b in zip(cpu, gpu))
    speedup = sum(r["wall_ms"] for r in cpu) / sum(r["wall_ms"] for r in gpu)
    print(f"Exact {exact}/33, speedup {speedup:.3f}x")
    if exact != report["summary"]["exact"] or speedup != report["summary"]["speedup"]:
        raise ValueError("Incorrect summary")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
