"""Word alignment, speaker assignment and reference-end completion latency."""
from collections import Counter
from functools import lru_cache
import math
import re


def words(text):
    text = re.sub(r"(\d+(?:\.\d+)?)%", r"\1 percent", text.lower())
    return re.findall(r"[a-z0-9']+|[\u4e00-\u9fff]", text)


def align(ref, hyp):
    """Levenshtein traceback. Return exact token pairs only for attribution."""
    if ref == hyp:
        return dict(enumerate(range(len(ref)))), Counter()
    prev = list(range(len(hyp) + 1))
    trace = [bytearray([2]) * len(prev)]
    for i, a in enumerate(ref, 1):
        row = bytearray([1])
        curr = [i]
        for j, b in enumerate(hyp, 1):
            costs = (prev[j-1] + (a != b), prev[j] + 1, curr[-1] + 1)
            curr.append(min(costs))
            row.append(costs.index(curr[-1]))
        trace.append(row)
        prev = curr
    i, j = len(ref), len(hyp)
    matched, edits = {}, Counter()
    while i or j:
        op = trace[i][j]
        i -= op != 2
        j -= op != 1
        if op == 0 and ref[i] == hyp[j]:
            matched[i] = j
        else:
            edits[("substitutions", "deletions", "insertions")[op]] += 1
    return matched, edits


def assignment(pairs):
    """Maximum one-to-one agreement. Engine sessions normally have <=6 speakers."""
    counts = Counter(pairs)
    left = sorted({a for a, _ in counts})
    right = sorted({b for _, b in counts})
    if len(left) > 12 or len(right) > 12:
        raise ValueError("Speaker assignment supports up to 12 labels")

    @lru_cache(None)
    def best(i, available):
        if i == len(left):
            return 0, ()
        optimum = best(i + 1, available)
        for b in available:
            n = counts[left[i], b]
            if n:
                score, mapping = best(i + 1, tuple(k for k in available if k != b))
                optimum = max(optimum, (score + n, mapping + ((b, left[i]),)))
        return optimum

    return dict(best(0, tuple(right))[1])


def changes(labels):
    return [i for i in range(1, len(labels)) if labels[i] != labels[i-1]]


def score(reference, metrics):
    sentences = reference["sentences"]
    turns = metrics["turns"]
    if (metrics.get("schemaVersion") != 2 or metrics.get("turnCount") != len(turns)
            or metrics.get("audioDurationMs") != reference["durationMs"]):
        raise ValueError("Replay schema, duration or turn count mismatch")
    ref = [(word, i) for i, s in enumerate(sentences) for word in words(s["text"])]
    hyp = [(word, i) for i, t in enumerate(turns) for word in words(t["source"])]
    matched, edits = align([w for w, _ in ref], [w for w, _ in hyp])
    expected = [sentences[i]["speaker"] for _, i in ref]
    actual = [(turns[i].get("speakerId") or "").strip() for _, i in hyp]
    mapping = assignment((expected[i], actual[j]) for i, j in matched.items() if actual[j])
    wrong = sorted(i + 1 for i, j in matched.items() if mapping.get(actual[j]) != expected[i])
    absent = [i + 1 for i in range(len(ref)) if i not in matched]
    delays, missing = [], []
    first = 0
    for index, s in enumerate(sentences, 1):
        last = first + len(words(s["text"]))
        hits = [turns[hyp[matched[i]][1]] for i in range(first, last) if i in matched]
        if not hits:
            missing.append(index)
        complete = len(hits) == last - first and all(
            (t.get("translation") or "").strip()
            and 0 <= t["asrCommittedRelMs"] <= t["translationDoneRelMs"] for t in hits)
        delays.append(max(t["translationDoneRelMs"] for t in hits) - s["endMs"] if complete else None)
        first = last
    times = sorted(d for d in delays if d is not None)
    return {
        "wer": sum(edits.values()) / len(ref), "referenceWords": len(ref),
        **{key: edits[key] for key in ("insertions", "deletions", "substitutions")},
        "unmatchedWords": absent, "missingSentences": len(missing), "missingSentenceIds": missing,
        "speakerErrors": len(wrong), "speakerErrorWords": wrong, "speakerMapping": mapping,
        "speakerScoredWords": len(matched), "referenceChanges": changes(expected),
        "observedChanges": changes(actual), "completionDelaysMs": delays,
        "incompleteSentences": delays.count(None), "promptLeaks": metrics.get("promptLeakCount", 0),
        **{f"latencyP{p}Ms": times[math.ceil(p * len(times) / 100)-1] if times else None
           for p in (50, 95)},
    }


GATES = ("wer", "deletions", "insertions", "substitutions", "missingSentences",
         "incompleteSentences", "speakerErrors", "latencyP50Ms", "latencyP95Ms", "promptLeaks")


def regressions(scores, limits, baseline=None, tolerance=None):
    errors = []
    tolerance = tolerance or {}
    if (set(limits) | set(tolerance)) - set(GATES):
        raise ValueError("Unknown gate metric")
    for name in GATES:
        cap = limits.get(name)
        if baseline and baseline[name] is not None:
            allowed = baseline[name] + tolerance.get(name, 0)
            cap = min(cap, allowed) if cap is not None else allowed
        value = scores[name]
        if cap is not None and (value is None or value > cap):
            errors.append(f"{name}={value} exceeds {cap}")
    return errors
