"""Deterministic PCM perturbation and a discrete-event queue model."""
from array import array
from copy import deepcopy
import math
import random
import sys

from scoring import words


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


def transform(data, reference, p):
    """Linear resampling changes pitch too. Pause follows each non-final sentence."""
    speed, gap, shift = p["speed"], p["pauseMs"], p["shiftMs"]
    ref = deepcopy(reference)
    rows = ref["sentences"]
    if gap and any(a["endMs"] > b["startMs"] for a, b in zip(rows, rows[1:])):
        raise ValueError("Cannot add pauses to overlapping speech")
    pcm = array("h", data)
    if sys.byteorder != "little":
        pcm.byteswap()
    if speed != 1:
        def sample(i):
            pos = min(i * speed, len(pcm) - 1)
            k = int(pos)
            return round(pcm[k] + (pcm[min(k+1, len(pcm)-1)] - pcm[k]) * (pos-k))
        pcm = array("h", (sample(i) for i in range(round(ref["durationMs"]/speed)*16)))
    out = array("h", [0]) * (shift * 16)
    cursor = 0
    for i, s in enumerate(rows):
        start, end = round(s["startMs"]/speed), round(s["endMs"]/speed)
        if start >= end:
            raise ValueError("Resampling collapsed a reference sentence")
        s.update(startMs=start + shift + i*gap, endMs=end + shift + i*gap)
        if gap and i < len(rows)-1:
            out.extend(pcm[cursor:end*16])
            out.extend(array("h", [0]) * (gap * 16))
            cursor = end * 16
    out.extend(pcm[cursor:])
    ref["durationMs"] = round(ref["durationMs"]/speed) + shift + gap*(len(rows)-1)
    rng = random.Random(p["seed"])
    if p["noise"] or p["gain"] != 1:
        for i, v in enumerate(out):
            value = round(v*p["gain"]) + rng.randint(-p["noise"], p["noise"])
            out[i] = min(32767, max(-32768, value))
    if p["dropEvery"]:
        step = p["dropEvery"] * 640
        for i in range(step-640, len(out), step):
            out[i:i+640] = array("h", [0]) * min(640, len(out)-i)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), ref


def simulate(source, p):
    """Freeze text, speaker labels, endpoints and service costs. Three serial workers."""
    trace, turns = [], deepcopy(source["turns"])
    arrivals, available = [], dict(asr=0, mt=0, tts=0)
    for index in range(math.ceil(source["audioDurationMs"]/40)):
        wall = index*40 + index%2*p["jitterMs"]
        arrivals.append(wall)
        trace.append(dict(event="frame", wallMs=wall, frame=index))

    def schedule(stage, ready, cost, turn):
        start = max(available[stage], ready)
        available[stage] = start + cost + p[stage+"Ms"]
        for event, time in (("enqueue", ready), ("dequeue", start), ("done", available[stage])):
            trace.append(dict(event=event, stage=stage, wallMs=time, waitMs=start-ready,
                              segmentId=turn["segmentId"], recordId=turn["recordId"]))
        return available[stage]

    for t in turns:
        end = t["audioEndMs"]
        if not 0 <= end <= source["audioDurationMs"]:
            raise ValueError("Turn endpoint outside input")
        arrival = arrivals[max(0, math.ceil(end/40)-1)]
        commit = schedule("asr", arrival, t["asrMs"] + t["speakerMs"], t)
        t["asrCommittedRelMs"] = commit
        t["asrMs"] += p["asrMs"]
        if t["translation"].strip():
            done = schedule("mt", commit, t["translateMs"], t)
            t.update(translationDoneRelMs=done, e2eLatencyMs=max(0, done-end))
            t["translateMs"] += p["mtMs"]
            if p["tts"]:
                schedule("tts", done, 0, t)
    return dict(schemaVersion=2, virtual=True, audioDurationMs=source["audioDurationMs"],
                turns=turns, turnCount=len(turns), subtitles=source.get("subtitles", []),
                promptLeakCount=source.get("promptLeakCount", 0),
                wallElapsedMs=max(max(available.values()), arrivals[-1]),
                labTrace=sorted(trace, key=lambda e: e["wallMs"]))
