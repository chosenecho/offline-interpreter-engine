"""Compare historical HAP or standalone device records to unmodified worker replays."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))
from scoring import score, words


def normalize(raw, length):
    if not length or length % 2 or raw.get("sampleRate", 16000) != 16000:
        raise ValueError("Expected nonempty mono PCM16LE at 16 kHz")
    duration = raw["durationMs"]
    if abs(duration * 32 - length) >= 32 or not raw["sentences"]:
        raise ValueError("Reference does not match PCM duration")
    rows = []
    for s in raw["sentences"]:
        a, b = s.get("startMs", s.get("start_ms")), s.get("endMs", s.get("end_ms"))
        if (type(a) != int or type(b) != int or not 0 <= a < b <= duration
                or not words(s["text"]) or not s["speaker"].strip()):
            raise ValueError("Invalid sentence time, text or speaker")
        rows.append(dict(text=s["text"], speaker=s["speaker"], startMs=a, endMs=b))
    return dict(durationMs=duration, sentences=rows)

STEMS = ("01_single_speaker_talk", "02_two_speaker_dialog")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def measure(metrics, ref, name):
    if metrics["fileName"] != name or metrics["targetLang"] != "zh" or not metrics["turns"]:
        raise ValueError("Wrong replay file, target or empty output")
    return dict(turns=metrics["turnCount"], speakers=metrics["speakerCount"],
                tts=metrics.get("tts") is not None, traceEvents=len(metrics.get("labTrace", [])),
                **score(ref, metrics))


def device_rows(directory, stem, digest, ref):
    for path in sorted(directory.glob("*/request.json")):
        req = read(path)
        if req.get("syntheticSample") != stem:
            continue
        folder = path.parent
        if req["pcmSha256"] != digest or req["targetLang"] != "zh":
            raise ValueError(f"Device PCM or target mismatch in {path}")
        metrics = folder / "metrics.json"
        m = read(metrics)
        if "hapSha256" in req:
            name = folder.name + ".pcm"
            summary = read(folder / "summary.json")
            entry, = summary["files"]
            if any(entry[key] != m[key] for key in ("fileName", "turnCount", "speakerCount", "promptLeakCount")):
                raise ValueError(f"Unrelated summary in {folder}")
            if summary.get("requestedVadPreset", req["requestedVadPreset"]) != req["requestedVadPreset"]:
                raise ValueError("Preset mismatch")
            source = "historical HAP"
            binary = req["hapSha256"]
        else:
            name = stem + ".pcm"
            binary = req["probeSha256"]
            source = "device CLI"
            if not m.get("labTrace") or req["metricsSha256"] != sha(metrics):
                raise ValueError("Missing trace or invalid device metrics")
        values = measure(m, ref, name)
        if values["tts"] != req["enableTts"]:
            raise ValueError("TTS mismatch")
        yield dict(source=source, case=folder.name, binarySha256=binary,
                   preset=req["requestedVadPreset"], metricsSha256=sha(metrics), **values)


def delta(phone, worker):
    changes = {k: phone[k] - worker[k] for k in ("wer", "speakerErrors", "turns", "speakers")}
    changes["completionDelaysMs"] = [a-b if a is not None and b is not None else None
                                    for a, b in zip(phone["completionDelaysMs"], worker["completionDelaysMs"], strict=True)]
    return changes


def traced_rows(folder, ref, digest, labels):
    report = read(folder / "report.json")
    if report["pcmSha256"] != digest or report["referenceSha256"] != sha(labels):
        raise ValueError("Suite PCM or reference mismatch")
    for run in report["runs"]:
        params = run["params"]
        if (run["mode"] != "cli" or run["pcmSha256"] != digest or params["fast"]
                or any(params[k] for k in ("asrMs", "mtMs", "ttsMs", "jitterMs"))):
            continue
        key = run["id"]
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", key):
            raise ValueError("Invalid run name")
        provenance = run["provenance"]
        path = folder / key / "metrics.json"
        if (provenance["exitCode"] or provenance["metricsSha256"] != sha(path)
                or sha(path.parent / "input.pcm") != digest or run["reference"] != ref):
            raise ValueError(f"Invalid provenance for {key}")
        cpu = measure(read(path), ref, "input.pcm")
        if not cpu["traceEvents"] or cpu["tts"] != params["tts"]:
            raise ValueError("Trace or TTS mismatch")
        yield dict(case=key, preset=params["preset"], binarySha256=provenance["probeSha256"],
                   metricsSha256=sha(path), **cpu)



def compare(fixtures, devices, worker, suite=None, stems=STEMS):
    rows = {}
    for stem in stems:
        pcm = fixtures / (stem + ".pcm")
        labels = fixtures / (stem + ".ref.json")
        ref = normalize(read(labels), pcm.stat().st_size)
        digest = sha(pcm)
        phones = [row for d in devices for row in device_rows(d, stem, digest, ref)]
        if not phones:
            raise ValueError(f"No device data for {stem}")
        row = dict(pcmSha256=digest, referenceSha256=sha(labels), devices=phones)
        if worker:
            hashes = (worker / "environment.txt").read_text(encoding="utf8").splitlines()
            for path in (pcm, labels):
                if f"{sha(path)}  fixtures/{path.name}" not in hashes:
                    raise ValueError(f"Worker hash mismatch for {path.name}")
            path = worker / (stem + ".metrics.json")
            cpu = measure(read(path), ref, pcm.name)
            row["worker"] = dict(case=worker.name, metricsSha256=sha(path), **cpu)
            for phone in phones:
                phone["minusWorker"] = delta(phone, cpu)
        if suite:
            row["suite"] = list(traced_rows(suite / stem, ref, digest, labels))
            if not row["suite"]:
                raise ValueError(f"No matching traced worker inputs for {stem}")
            for phone in phones:
                phone["minusSuite"] = {cpu["case"]: delta(phone, cpu) for cpu in row["suite"]
                                       if (cpu["preset"], cpu["tts"]) == (phone["preset"], phone["tts"])}
        rows[stem] = row
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=Path("out/fixtures"))
    parser.add_argument("--device", type=Path, required=True, action="append")
    parser.add_argument("--suite", type=Path)
    parser.add_argument("--sample", choices=STEMS, action="append")
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = compare(args.fixtures, args.device, args.worker, args.suite, args.sample or STEMS)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf8")
