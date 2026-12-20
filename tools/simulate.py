"""One-command Linux/WSL speech regression, using the actual C API."""
import argparse
from array import array
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "out/sim-build"
CACHE = Path.home() / ".cache/offline-interpreter-alpha"
CASES = {"single": "01_single_speaker_talk", "dialogue": "02_two_speaker_dialog"}


def build():
    llama = Path(os.getenv("LLAMA_CPP_DIR", CACHE / "llama")).resolve()
    if not (llama / "include/llama.h").exists():
        raise ValueError("Set LLAMA_CPP_DIR to the pinned llama.cpp checkout")
    if not (BUILD / "CMakeCache.txt").exists() or (
            f"LLAMA_CPP_DIR:PATH={llama}\n" not in (BUILD / "CMakeCache.txt").read_text()):
        subprocess.run(["cmake", "-S", ROOT, "-B", BUILD, "-G", "Ninja",
                        "-DCMAKE_BUILD_TYPE=Release", "-DOFFLINE_AI_BUILD_CLI=ON",
                        "-DENABLE_LLAMA_CPP=ON", f"-DLLAMA_CPP_DIR={llama}"], check=True)
    subprocess.run(["cmake", "--build", BUILD, "--target", "simulate_pcm", "-j", "8"], check=True)
    return BUILD / "simulate_pcm"


def audio(path, ref, args):
    if path.suffix.lower() == ".wav":
        with wave.open(str(path)) as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, 16000):
                raise ValueError("WAV must be 16 kHz mono PCM16")
            data = w.readframes(w.getnframes())
    elif path.suffix.lower() == ".pcm":
        data = path.read_bytes()
    else:
        raise ValueError("Expected WAV or PCM")
    if not data or len(data) % 2:
        raise ValueError("Empty or truncated PCM")
    raw = array("h", data)
    labels = []
    if ref:
        meta = json.loads(ref.read_text(encoding="utf-8-sig"))
        if meta.get("sampleRate", 16000) != 16000 or abs(meta["durationMs"]*16-len(raw)) >= 16:
            raise ValueError("Reference duration or sample rate mismatch")
        labels = meta["sentences"]
        if not labels:
            raise ValueError("Missing reference sentences")
    elif args.pause is not None:
        raise ValueError("--pause requires --reference or a built-in case")
    out = array("h")

    def add(samples):
        if args.speed == 1:
            out.extend(samples)
        else:
            for i in range(round(len(samples) / args.speed)):
                pos = i * args.speed
                j = int(pos)
                out.append(round(samples[j] + (pos-j)*(samples[min(j+1,len(samples)-1)]-samples[j])))

    last = 0
    for i, row in enumerate(labels):
        start, end = row["start_ms"]*16, row["end_ms"]*16
        if (not isinstance(start, int) or not isinstance(end, int) or not last <= start < end <= len(raw)
                or not row["text"].strip() or not row["speaker"]):
            raise ValueError("Invalid reference segment")
        if i and args.pause is not None:
            out.extend(array("h", [0]) * (args.pause*16))
        else:
            add(raw[last:start])
        row["start_ms"] = len(out)/16
        add(raw[start:end])
        row["end_ms"] = len(out)/16
        last = end
    add(raw[last:])
    if args.gain != 1 or args.noise is not None:
        rng = random.Random(args.seed)
        sigma = 0
        if args.noise is not None:
            sigma = math.sqrt(sum(x*x for x in out)/len(out)) * 10**(-args.noise/20)
        for i, x in enumerate(out):
            v = (x + (rng.gauss(0, sigma) if sigma else 0))*args.gain
            out[i] = max(-32768, min(32767, round(v)))
    return out.tobytes(), labels


def sentences(events):
    cards, done = {}, {}
    for line in events.decode().splitlines():
        ms, kind, payload = line.split("\t", 2)
        if kind == "subtitles":
            cards = {c["id"]: c for c in json.loads(payload)}
        elif kind == "subtitleUpsert":
            c = json.loads(payload)["card"]
            cards[c["id"]] = c
        else:
            continue
        for c in cards.values():
            for s in c["sentences"]:
                if s["state"] == "done" and s["translation"].strip():
                    done.setdefault((c["id"], s["idx"], s["source"], s["translation"]), int(ms))
    return [dict(text=s["source"], speaker=s["speakerId"] or c["speakerId"],
                 translation=s["translation"], done_ms=done.get((c["id"], s["idx"], s["source"],
                                                                  s["translation"])) if s["state"] == "done" else None)
            for c in cards.values() for s in c["sentences"]]


def tokens(text, chinese):
    text = re.sub(r"(\d)%", r"\1 percent", text.lower())
    return re.findall(r"[^\W_]" if chinese else r"\d+(?:\.\d+)?|[a-z]+(?:'[a-z]+)*|[\u3400-\u9fff]", text)


def align(a, b):
    # Keep only one distance row and one byte per traceback cell.
    if a == b:
        return dict(deletions=0, insertions=0, substitutions=0), dict(enumerate(range(len(a))))
    prev = list(range(len(b)+1))
    trace = []
    for i, x in enumerate(a, 1):
        row, path = [i], bytearray()
        for j, y in enumerate(b, 1):
            costs = (prev[j-1]+(x != y), prev[j]+1, row[-1]+1)
            row.append(min(costs))
            path.append(costs.index(row[-1]))
        trace.append(path)
        prev = row
    i, j = len(a), len(b)
    counts = dict(deletions=0, insertions=0, substitutions=0)
    pairs = {}
    while i or j:
        op = 2 if not i else 1 if not j else trace[i-1][j-1]
        i -= op != 2
        j -= op != 1
        if not op and a[i] == b[j]:
            pairs[i] = j
        else:
            counts[("substitutions", "deletions", "insertions")[op]] += 1
    return counts, pairs


def score(ref, got):
    chinese = any(re.search(r"[\u3400-\u9fff]", r["text"]) for r in ref)

    def expand(rows):
        seq, owner, cuts = [], [], []
        for i, r in enumerate(rows):
            words = tokens(r["text"], chinese)
            if not words:
                raise ValueError("No scoreable text in segment")
            seq.extend(words)
            owner.extend([i]*len(words))
            cuts.append(len(seq))
        return seq, owner, set(cuts[:-1])

    a, ai, ac = expand(ref)
    b, bi, bc = expand(got)
    errors, match = align(a, b)
    # Cluster names are arbitrary. Maximize agreement over one-to-one assignments.
    expected = sorted({r["speaker"] for r in ref})
    actual = sorted({r["speaker"] for r in got if r["speaker"]})
    if max(len(expected),len(actual)) > 7:
        raise ValueError("At most 7 speakers supported for labeled scoring")
    votes = [(ref[ai[i]]["speaker"], got[bi[j]]["speaker"]) for i,j in match.items()]
    options = actual + [None]*max(0, len(expected)-len(actual))
    mapping = max((dict(zip(expected,p)) for p in itertools.permutations(options,len(expected))),
                  key=lambda m: sum(bool(y) and m[x] == y for x,y in votes))
    wrong = sorted(i+1 for i,j in match.items() if not got[bi[j]]["speaker"] or
                   mapping[ref[ai[i]]["speaker"]] != got[bi[j]]["speaker"])
    cuts = [(i,j) for i,j in match.items() if match.get(i-1) == j-1 and i and j]
    merges = sorted(i for i,j in cuts if i in ac and j not in bc)
    # A reference turn may contain several complete sentences.
    optional = set()
    offset = 0
    for r in ref:
        for pos in r.get("optionalCuts", []):
            optional.add(offset + pos)
        offset += len(tokens(r["text"], chinese))
    extra = {i for i,j in cuts if i not in ac and j in bc}
    splits = sorted(extra - optional)
    delays = []
    for n, r in enumerate(ref):
        times = [got[bi[match[i]]]["done_ms"] if i in match else None
                 for i in range(len(a)) if ai[i] == n]
        if None not in times:
            delays.append(round(max(times)-r["end_ms"]))
    delays.sort()
    def pct(p):
        return delays[math.ceil(len(delays)*p)-1] if delays else None
    return dict(**errors, unit="CER" if chinese else "WER", errorRate=sum(errors.values())/len(a),
                speakerErrorPositions=wrong, mergedAt=merges, splitAt=splits, optionalSplits=sorted(extra & optional),
                latencySamples=len(delays), p50Ms=pct(.5), p90Ms=pct(.9))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    src = p.add_mutually_exclusive_group()
    src.add_argument("--case", choices=CASES, default="dialogue")
    src.add_argument("--all", action="store_true")
    src.add_argument("--input", type=Path)
    p.add_argument("--reference", type=Path)
    p.add_argument("--models", type=Path, default=ROOT/"out/models")
    p.add_argument("--output", type=Path)
    p.add_argument("--target", choices=("zh","en"), default="zh")
    p.add_argument("--gain", type=float, default=1)
    p.add_argument("--speed", type=float, default=1)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--noise", type=float, help="White noise SNR in dB")
    p.add_argument("--pause", type=int, help="Replace labeled gaps (ms)")
    opts = p.parse_args()
    if (not .25 <= opts.speed <= 4 or not 0 <= opts.gain <= 20 or
            opts.pause is not None and not 0 <= opts.pause <= 10000 or
            opts.noise is not None and not -30 <= opts.noise <= 100 or
            opts.reference and not opts.input):
        p.error("Check speed, gain, pause, noise or reference arguments")
    folder = opts.output or ROOT/"out/simulation"/str(time.time_ns())
    folder.mkdir(parents=True, exist_ok=False)
    report = dict(settings=dict(vars(opts), mode="realtime"), cases=[])
    try:
        exe = build()
        report["binarySha256"] = hashlib.sha256(exe.read_bytes()).hexdigest()
        revision = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                  text=True, capture_output=True)
        report["head"] = revision.stdout.strip() or None
        report["availableWeights"] = {str(p.relative_to(opts.models)): p.stat().st_size
                             for p in sorted(opts.models.glob("*/*")) if p.suffix in (".gguf", ".onnx") and p.is_file()}
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, [
            str(ROOT/"out/runtime"), env.get("LD_LIBRARY_PATH"), str(CACHE/"runtime")]))
        for name in (CASES if opts.all else ["input" if opts.input else opts.case]):
            path = opts.input or ROOT/"out/fixtures"/(CASES[name]+".pcm")
            ref = opts.reference if opts.input else path.with_suffix(".ref.json")
            data, labels = audio(path, ref, opts)
            if name == "dialogue":
                for r in labels:
                    r["optionalCuts"] = [len(tokens(r["text"][:m.start()], False))
                                         for m in re.finditer(r"[.!?]\s+[A-Z]", r["text"])]
            start = time.monotonic()
            log = folder/(name+".log")
            with log.open("wb") as err:
                run = subprocess.run([exe, opts.models, opts.target], input=data,
                                     stdout=subprocess.PIPE, stderr=err, env=env,
                                     timeout=180+len(data)/3200)
            if run.returncode:
                raise RuntimeError(f"SDK driver exited {run.returncode}, see {log}")
            got = sentences(run.stdout)
            metrics = score(labels, got) if labels else {}
            missing = sum(s["done_ms"] is None for s in got)
            fail = not got or missing or any(metrics.get(k) for k in
                       ("errorRate","speakerErrorPositions","mergedAt","splitAt"))
            status = "FAIL" if fail else "PASS" if labels else "UNSCORED"
            row = dict(name=name, status=status, audioSeconds=len(data)/32000,
                       elapsedSeconds=round(time.monotonic()-start, 2),
                       pcmSha256=hashlib.sha256(data).hexdigest(), reference=labels,
                       translated=len(got)-missing, segments=got, metrics=metrics)
            report["cases"].append(row)
            print(name, status, f"{row['elapsedSeconds']}s", f"translated={len(got)-missing}/{len(got)}",
                  json.dumps(metrics, ensure_ascii=False), flush=True)
        code = int(any(r["status"]=="FAIL" for r in report["cases"]))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, EOFError, wave.Error,
            subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
        print("ERROR:", exc, file=sys.stderr)
        code = 2
    report["exitCode"] = code
    result = folder/"result.json"
    result.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str)+"\n", encoding="utf8")
    print(result)
    return code


if __name__ == "__main__":
    if os.name == "nt":
        args = sys.argv[1:]
        # Use the Windows cwd to resolve relative arguments before entering WSL.
        for i, arg in enumerate(args):
            if i and args[i-1] in ("--models","--reference","--input","--output"):
                args[i] = subprocess.check_output(["wsl.exe","-e","wslpath","-a",
                                                   Path(arg).resolve().as_posix()], text=True).strip()
        raise SystemExit(subprocess.call(["wsl.exe","-e","python3","tools/simulate.py",*args], cwd=ROOT))
    try:
        sys.exit(main())
    except OSError as exc:
        print("ERROR:", exc, file=sys.stderr)
        sys.exit(2)
