"""Standalone scoring for schema v2 replay metrics."""
from __future__ import annotations

import argparse, itertools, json, math, re, sys, time
from pathlib import Path
from typing import Any
from uuid import UUID

SNAPSHOT_VERSION = 2
GATE_VERSION = 1

FIXTURES_DIR = Path("replay_fixtures")
RESULTS_DIR = Path("replay_results")
LEAK_RE = re.compile(r"(?:前文参考|待翻译文本|仅[作做]语境|参考上面的信息|不需要翻译上文|勿译)")

DANGLING_TAIL_WORDS = {
    "that", "with", "to", "of", "for", "and", "or", "but", "from", "in", "on", "at", "by", "about", "into", "as",
    "is", "are", "was", "were", "the", "a", "an", "my", "your", "our", "their", "his", "her", "this", "these", "those",
    "whether", "because", "which", "who", "where", "when", "if", "while", "although", "though", "unless", "until",
    "before", "after", "there's", "it's", "that's", "what's", "one", "uh", "um",
    "的", "地", "得", "和", "与", "或", "但", "但是", "因为", "所以", "如果", "虽然", "当", "在", "把", "被", "对", "给", "向", "从",
}
STANDALONE_ACKS = {
    "yes", "no", "yeah", "thank you", "thanks", "okay", "ok", "right", "sure", "agreed",
    "perfect", "that's not true", "it's not theft", "this is just competition", "good morning",
}


def normalize_words(text: str) -> list[str]:
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff']+", " ", re.sub(r"(\d+(?:\.\d+)?)%", r"\1 percent", text).lower()).strip()
    tokens: list[str] = []
    for part in cleaned.split():
        buf: list[str] = []
        for ch in part:
            if "\u4e00" <= ch <= "\u9fff":
                if buf:
                    tokens.append("".join(buf)); buf = []
                tokens.append(ch)
            else:
                buf.append(ch)
        if buf:
            tokens.append("".join(buf))
    return tokens


def levenshtein(ref: list[str], hyp: list[str]) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        curr = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + (0 if r == h else 1))
        prev = curr
    return prev[-1]


def compute_wer(ref_text: str, hyp_text: str) -> float:
    rw, hw = normalize_words(ref_text), normalize_words(hyp_text)
    return levenshtein(rw, hw) / len(rw) if rw else 0.0


def percentile(vals: list[float], ratio: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return s[min(len(s) - 1, max(0, math.ceil(len(s) * ratio) - 1))]


def score_single_file(metrics: dict[str, Any], ref: dict[str, Any] | None) -> dict[str, Any]:
    turns: list[dict[str, Any]] = metrics.get("turns", [])
    subs: list[dict[str, Any]] = metrics.get("subtitles", [])
    hyp_full = " ".join(t.get("source", "") for t in turns) if turns else " ".join(s.get("originalText", "") for s in subs)
    all_tr = [t.get("translation", "") for t in turns] + [s.get("translatedText", "") for s in subs]
    prompt_leaks = max(int(metrics.get("promptLeakCount", 0)), sum(1 for txt in all_tr if LEAK_RE.search(txt or "")))
    audio_dur_ms = int(metrics.get("audioDurationMs", 0))
    translated_n = sum(1 for t in turns if (t.get("translation") or "").strip())
    untranslated = sum(1 for t in turns if (t.get("role") or "OTHER").upper() == "OTHER" and (t.get("source") or "").strip() and not (t.get("translation") or "").strip())
    max_e2e = max((int(t.get("e2eLatencyMs", 0)) for t in turns if (t.get("translation") or "").strip()), default=0)

    backtracks = echoes = tiny_slices = out_of_range = dangling = short_frags = lower_cont = 0
    turn_toks = [normalize_words(t.get("source", "")) for t in turns]
    for i, t in enumerate(turns):
        s_ms, e_ms = int(t.get("audioStartMs", 0)), int(t.get("audioEndMs", 0))
        src_s, words = (t.get("source") or "").strip(), turn_toks[i]
        if s_ms < 0 or e_ms < s_ms or (audio_dur_ms > 0 and (s_ms > audio_dur_ms or e_ms > audio_dur_ms)):
            out_of_range += 1
        is_eof = (i + 1 == len(turns)) and audio_dur_ms > 0 and (audio_dur_ms - e_ms <= 400)
        if not is_eof and len(words) >= 4 and (e_ms - s_ms) < 350:
            tiny_slices += 1
        if src_s.endswith((",", "，", ":", "：", "、")) or (words and words[-1] in DANGLING_TAIL_WORDS):
            dangling += 1
        if 0 < len(words) <= 4 and " ".join(words) not in STANDALONE_ACKS:
            short_frags += 1
        if i > 0:
            if src_s and src_s[0].islower():
                lower_cont += 1
            prev_e = int(turns[i - 1].get("audioEndMs", 0))
            if s_ms + 150 < prev_e:
                backtracks += 1
            pw, cw = turn_toks[i - 1], words
            jump = (t.get("segmentId") != turns[i - 1].get("segmentId")) or (abs(s_ms - prev_e) >= 50)
            hit = False
            if pw and cw:
                for k in range(min(10, len(pw), len(cw)), 1, -1):
                    if pw[-k:] == cw[:k] and (k >= 3 or (sum(len(w) for w in cw[:k]) >= 5 and (jump or len(cw) == 2))):
                        hit = True; break
                if not hit and jump and len(cw) >= 2 and len(cw[0]) >= 4 and pw[-1] == cw[0] == cw[1]:
                    hit = True
            if hit:
                echoes += 1

    first_idx: dict[int, int] = {}
    for i, t in enumerate(turns):
        rid = t.get("recordId")
        if isinstance(rid, int) and rid not in first_idx:
            first_idx[rid] = i
    pos = [first_idx[s["id"]] for s in subs if isinstance(s.get("id"), int) and s["id"] in first_idx]
    card_inv = sum(1 for j in range(1, len(pos)) if pos[j] < pos[j - 1])
    used_spk = {x for x in ([t.get("speakerId") for t in turns] + [s.get("speakerId") for s in subs]) if isinstance(x, str) and x}
    orphan_spk = sum(1 for sp in (metrics.get("speakers") or []) if isinstance(sp, dict) and sp.get("id") and sp["id"] not in used_spk)
    same_spk_splits = sum(1 for i in range(1, len(subs)) if isinstance(subs[i].get("speakerId"), str) and subs[i]["speakerId"] and subs[i]["speakerId"] == subs[i - 1].get("speakerId"))

    tb = metrics.get("tts") if isinstance(metrics.get("tts"), dict) else None
    tts_sum = {
        k: (float(tb.get(k, 0.0)) if k in ("deadSilenceRatio", "liveRtfP50", "liveRtfP90") else int(tb.get(k, 0)))
        for k in ("clauseCount", "audioTotalMs", "deadSilenceMs", "deadSilenceRatio", "interClauseGapP50Ms",
                  "interClauseGapP90Ms", "interClauseGapMaxMs", "liveRtfP50", "liveRtfP90", "underrunCount",
                  "underrunMs", "rendererRecreateCount", "ttfaP50Ms")
    } if (tb and int(tb.get("clauseCount", 0)) > 0) else None

    if tts_sum is not None and "translationChars" in tb:
        tts_sum.update(translationChars=int(tb["translationChars"]), synthesizedChars=int(tb["synthesizedChars"]))

    res: dict[str, Any] = {
        "fileName": metrics.get("fileName", ""), "targetLang": metrics.get("targetLang", ""),
        "turnCount": int(metrics.get("turnCount", len(turns))), "cardCount": len(subs),
        "translatedTurnCount": translated_n, "untranslatedTurns": untranslated,
        "speakerCount": int(metrics.get("speakerCount", 0)), "expectedSpeakers": ref.get("expectedSpeakers", 0) if ref else 0,
        "promptLeaks": prompt_leaks, "turnP50LatencyMs": int(metrics.get("p50LatencyMs", 0)),
        "turnP90LatencyMs": int(metrics.get("p90LatencyMs", 0)), "maxE2eLatencyMs": max_e2e,
        "maxPartialGapMs": int(metrics.get("maxPartialGapMs", 0)), "skippedBusyPartials": int(metrics.get("skippedBusyPartialCount", 0)),
        "avgCachedTokens": float(metrics.get("avgCachedTokens", 0.0)), "boundaryEchoCount": echoes,
        "timestampBacktracks": backtracks, "tinySliceCount": tiny_slices, "timestampOutOfRange": out_of_range,
        "cardOrderInversions": card_inv, "orphanSpeakers": orphan_spk,
        "maxLengthSplits": sum(1 for t in turns if (t.get("cause") or "") == "maxLength"),
        "sameSpeakerCardSplits": same_spk_splits, "danglingTails": dangling,
        "danglingTailRate": round(dangling / max(1, len(turns)), 4) if turns else 0.0,
        "commaCommits": sum(1 for t in turns if (t.get("source") or "").strip().endswith((",", "，"))),
        "orphanShortFrags": short_frags, "lowercaseContStarts": lower_cont, "refSentenceSplitRate": None,
        "tts": tts_sum, "audioDurationMs": audio_dur_ms, "wallElapsedMs": int(metrics.get("wallElapsedMs", 0)),
        "perf": metrics.get("perf") or None, "wer": None, "der": None,
        "refSentenceP50LatencyMs": None, "refSentenceP90LatencyMs": None, "matchedRefSentences": 0, "totalRefSentences": 0,
        "missingRefBoundaries": None, "extraTurnBoundaries": None,
    }
    if not ref or not ref.get("sentences"):
        return res

    ref_sents: list[dict[str, Any]] = ref.get("sentences", [])
    res["totalRefSentences"] = len(ref_sents)
    res["wer"] = round(compute_wer(" ".join(s["text"] for s in ref_sents), hyp_full), 4)
    # Equal word streams can still move an attribution into the wrong sentence.
    # Compare exact word offsets only when they share a coordinate system.
    ref_tokens = [normalize_words(s["text"]) for s in ref_sents]
    if (ref_tokens and all(ref_tokens) and all(turn_toks) and
            list(itertools.chain.from_iterable(ref_tokens)) == list(itertools.chain.from_iterable(turn_toks))):
        ref_ends = set(itertools.accumulate(map(len, ref_tokens[:-1])))
        hyp_ends = set(itertools.accumulate(map(len, turn_toks[:-1])))
        res["missingRefBoundaries"] = len(ref_ends - hyp_ends)
        res["extraTurnBoundaries"] = len(hyp_ends - ref_ends)
    units = [{"words": set(normalize_words(t.get("source", ""))), "start_ms": int(t.get("audioStartMs", 0)),
              "end_ms": int(t.get("audioEndMs", 0)), "done_ms": int(t.get("translationDoneRelMs", 0)),
              "speaker": t.get("speakerId") or "UNK", "has_trans": bool((t.get("translation") or "").strip())} for t in turns]
    ref_lats, pair_r, pair_h, split_n = [], [], [], 0
    for rs in ref_sents:
        rw, rs0, rs1 = set(normalize_words(rs["text"])), int(rs["start_ms"]), int(rs["end_ms"])
        best_u, best_s, ov_n = None, -1.0, 0
        for u in units:
            wo = len(rw & u["words"]) / max(1, len(rw))
            to = max(0, min(rs1, u["end_ms"]) - max(rs0, u["start_ms"])) / max(1, rs1 - rs0)
            if wo >= 0.20 and to >= 0.15:
                ov_n += 1
            sc = 0.65 * wo + 0.35 * to
            if sc > best_s:
                best_s, best_u = sc, u
        if ov_n >= 2:
            split_n += 1
        if best_u is not None and best_s >= 0.25:
            res["matchedRefSentences"] += 1
            if best_u["has_trans"] and best_u["done_ms"] > 0:
                ref_lats.append(max(0.0, float(best_u["done_ms"] - rs1)))
            pair_r.append(rs["speaker"]); pair_h.append(best_u["speaker"])
    if ref_sents:
        res["refSentenceSplitRate"] = round(split_n / len(ref_sents), 4)
    if ref_lats:
        res["refSentenceP50LatencyMs"] = int(round(percentile(ref_lats, 0.50)))
        res["refSentenceP90LatencyMs"] = int(round(percentile(ref_lats, 0.90)))
    if pair_r:
        rl, hl = sorted(set(pair_r)), sorted(set(pair_h))
        best_m = 0
        if len(hl) <= 6 and len(rl) <= 6:
            big, small, flip = (hl, rl, False) if len(hl) >= len(rl) else (rl, hl, True)
            for perm in itertools.permutations(big, len(small)):
                mp = dict(zip(perm, small)) if flip else dict(zip(small, perm))
                best_m = max(best_m, sum(1 for r, h in zip(pair_r, pair_h) if mp.get(r) == h))
        res["der"] = round(1.0 - (best_m / len(pair_r)), 4)
    return res


def check_gates(r: dict[str, Any], args: argparse.Namespace) -> list[str]:
    fn = r["fileName"]
    eff_p90 = r["refSentenceP90LatencyMs"] if r["refSentenceP90LatencyMs"] is not None else r["turnP90LatencyMs"]
    checks: list[tuple[bool, str]] = [
        (args.gate_require_ref_boundaries and r["missingRefBoundaries"] != 0,
         f"{fn}: missingRefBoundaries={r['missingRefBoundaries']} (requires identical normalized words and all reference boundaries)"),
        (r["turnCount"] <= 0, f"{fn}: no speech turns (use interpreter_probe --expect-silence for silence)"),
        (r["promptLeaks"] > 0, f"{fn}: promptLeaks={r['promptLeaks']} > 0"),
        (r["turnCount"] > 0 and r.get("translatedTurnCount", 0) == 0, f"{fn}: translatedTurnCount=0 (targetLang={r.get('targetLang', '')})"),
        (r["untranslatedTurns"] > args.gate_max_untranslated, f"{fn}: untranslatedTurns={r['untranslatedTurns']} > {args.gate_max_untranslated}"),
        (r["timestampOutOfRange"] > 0, f"{fn}: timestampOutOfRange={r['timestampOutOfRange']} > 0"),
        (r["boundaryEchoCount"] > args.gate_max_echoes, f"{fn}: boundaryEchoCount={r['boundaryEchoCount']} > {args.gate_max_echoes}"),
        (r["timestampBacktracks"] > args.gate_max_backtracks, f"{fn}: timestampBacktracks={r['timestampBacktracks']} > {args.gate_max_backtracks}"),
        (r["tinySliceCount"] > args.gate_max_tiny_slices, f"{fn}: tinySliceCount={r['tinySliceCount']} > {args.gate_max_tiny_slices}"),
        (r["cardOrderInversions"] > args.gate_max_card_inversions, f"{fn}: cardOrderInversions={r['cardOrderInversions']} > {args.gate_max_card_inversions}"),
        (r["orphanSpeakers"] > 0, f"{fn}: orphanSpeakers={r['orphanSpeakers']} > 0"),
        (r["wer"] is not None and r["wer"] > args.gate_max_wer, f"{fn}: WER={(r['wer'] or 0)*100:.1f}% > {args.gate_max_wer*100:.1f}%"),
        (r["der"] is not None and r["der"] > args.gate_max_der, f"{fn}: DER={(r['der'] or 0)*100:.1f}% > {args.gate_max_der*100:.1f}%"),
        (eff_p90 > args.gate_max_p90_ms, f"{fn}: SentP90={eff_p90}ms > {args.gate_max_p90_ms}ms"),
        (r["maxE2eLatencyMs"] > args.gate_max_e2e_ms, f"{fn}: maxE2E={r['maxE2eLatencyMs']}ms > {args.gate_max_e2e_ms}ms"),
        (args.gate_max_maxlen_cuts is not None and r["maxLengthSplits"] > args.gate_max_maxlen_cuts, f"{fn}: maxLengthSplits={r['maxLengthSplits']} > {args.gate_max_maxlen_cuts}"),
        (args.gate_max_same_spk_splits is not None and r["sameSpeakerCardSplits"] > args.gate_max_same_spk_splits, f"{fn}: sameSpeakerCardSplits={r['sameSpeakerCardSplits']} > {args.gate_max_same_spk_splits}"),
        (args.gate_max_dangling_rate is not None and r["danglingTailRate"] > args.gate_max_dangling_rate, f"{fn}: danglingTailRate={r['danglingTailRate']*100:.1f}% > {(args.gate_max_dangling_rate or 0)*100:.1f}%"),
    ]
    tts = r.get("tts")
    if getattr(args, "gate_require_speech", False):
        if not tts or tts.get("audioTotalMs", 0) <= 0 or tts.get("translationChars", 0) <= 0:
            checks.append((True, f"{fn}: missing speech output or coverage data"))
        elif tts.get("synthesizedChars") != tts["translationChars"]:
            checks.append((True, f"{fn}: speech input length differs from translation"))
    if isinstance(tts, dict):
        checks.append((args.gate_max_tts_gap_p90_ms is not None and tts["interClauseGapP90Ms"] > args.gate_max_tts_gap_p90_ms,
                       f"{fn}: ttsGapP90={tts['interClauseGapP90Ms']}ms > {args.gate_max_tts_gap_p90_ms}ms"))
        checks.append((args.gate_max_tts_underruns is not None and tts["underrunCount"] > args.gate_max_tts_underruns,
                       f"{fn}: ttsUnderruns={tts['underrunCount']} > {args.gate_max_tts_underruns}"))
    return [msg for failed, msg in checks if failed]


def replay_id(value):
    try:
        uid = UUID(value) if isinstance(value, str) else None
    except ValueError:
        uid = None
    if uid is None or uid.version != 4:
        raise ValueError("Missing or invalid device runId")
    return str(uid)


def gate_options(args):
    return {key: value for key, value in vars(args).items() if key.startswith("gate_")}


def cmd_score(args: argparse.Namespace) -> None:
    if getattr(args, "gate_require_speech", False):
        args.gate = True
    m_dir = Path(args.metrics_dir) if args.metrics_dir else RESULTS_DIR
    f_dir = Path(args.fixtures_dir) if getattr(args, "fixtures_dir", None) else FIXTURES_DIR
    m_files = sorted(m_dir.glob("*.metrics.json"))
    if not m_files:
        raise RuntimeError(f"No *.metrics.json files found in {m_dir}")
    base_map = {}
    if args.baseline:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        base_map = {row["fileName"]: row for row in baseline["results"]}
    rows = []
    identities = set()
    for mf in m_files:
        metrics = json.loads(mf.read_text(encoding="utf-8"))
        uid = metrics.get("runId")
        speech = metrics.get("speechRequired")
        if uid is not None or speech is not None:
            uid = replay_id(uid)
            if type(speech) is not bool:
                raise ValueError(f"{mf}: missing speech mode")
            if speech and args.gate:
                args.gate_require_speech = True
        identities.add((uid, speech))
        ref = f_dir / (mf.name.removesuffix(".metrics.json") + ".ref.json")
        rows.append(score_single_file(metrics, json.loads(ref.read_text(encoding="utf-8")) if ref.exists() else None))
    if len(identities) != 1:
        raise ValueError("Mixed device runIds or speech modes")
    run_id, _ = identities.pop()

    if args.baseline:
        missing = {row["fileName"] for row in rows} - base_map.keys()
        if missing:
            raise ValueError(f"Missing baseline entries: {sorted(missing)}")

    hdr = f"{'File':<26} | {'Turns':>5} | {'Spk':>5} | {'WER':>6} | {'DER':>6} | {'SentP50':>8} | {'SentP90':>8} | {'MaxGap':>7} | {'Leaks':>5} | {'KVCache':>7}"
    print(f"\n=== Offline Replay Benchmark Report ===\n{hdr}\n{'-' * len(hdr)}")
    gate_failures: list[str] = []
    for r in rows:
        p50 = r["refSentenceP50LatencyMs"] if r["refSentenceP50LatencyMs"] is not None else r["turnP50LatencyMs"]
        p90 = r["refSentenceP90LatencyMs"] if r["refSentenceP90LatencyMs"] is not None else r["turnP90LatencyMs"]
        spk_s = f"{r['speakerCount']}/{r['expectedSpeakers']}" if r["expectedSpeakers"] else str(r["speakerCount"])
        wer_s = f"{r['wer']*100:.1f}%" if r["wer"] is not None else "n/a"
        der_s = f"{r['der']*100:.1f}%" if r["der"] is not None else "n/a"
        sr_s = f"{r['refSentenceSplitRate']*100:.1f}%" if r["refSentenceSplitRate"] is not None else "n/a"
        print(f"{r['fileName']:<26} | {r['turnCount']:>5} | {spk_s:>5} | {wer_s:>6} | {der_s:>6} | {p50/1000:>7.2f}s | {p90/1000:>7.2f}s | {r['maxPartialGapMs']:>5}ms | {r['promptLeaks']:>5} | {r['avgCachedTokens']:>7.1f}")
        print(f"  quality: maxE2E={r['maxE2eLatencyMs']/1000:.2f}s | echoes={r['boundaryEchoCount']} | backtracks={r['timestampBacktracks']} | tinySlices={r['tinySliceCount']} | outOfRange={r['timestampOutOfRange']} | untrans={r['untranslatedTurns']} | cardInv={r['cardOrderInversions']} | orphanSpk={r['orphanSpeakers']}")
        print(f"  coherence: cards={r['cardCount']} | maxLenCuts={r['maxLengthSplits']} | sameSpkSplits={r['sameSpeakerCardSplits']} | dangling={r['danglingTails']} ({r['danglingTailRate']*100:.1f}%) | commaCuts={r['commaCommits']} | shortFrags={r['orphanShortFrags']} | lowerCont={r['lowercaseContStarts']} | refSplitRate={sr_s}")
        if r["missingRefBoundaries"] is not None:
            print(f"  boundaries: missing={r['missingRefBoundaries']} | extra={r['extraTurnBoundaries']}")
        if isinstance(r.get("tts"), dict):
            t = r["tts"]
            print(f"  tts: clauses={t['clauseCount']} | aud={t['audioTotalMs']/1000:.1f}s | deadSil={t['deadSilenceMs']/1000:.1f}s ({t['deadSilenceRatio']*100:.1f}%) | gapP50/P90/Max={t['interClauseGapP50Ms']}/{t['interClauseGapP90Ms']}/{t['interClauseGapMaxMs']}ms | rtfP50/P90={t['liveRtfP50']:.2f}x/{t['liveRtfP90']:.2f}x | underruns={t['underrunCount']}({t['underrunMs']}ms) | recreates={t['rendererRecreateCount']} | ttfaP50={t['ttfaP50Ms']}ms")
        if isinstance(r.get("perf"), dict):
            pf = r["perf"]
            print(f"  perf: cpu={pf.get('procCpuMs', 0)}ms (rtf={pf.get('cpuRtf', 0):.2f}x) | asrEnc={pf.get('asrEncoderMsTotal', 0)}ms asrPf={pf.get('asrPrefillMsTotal', 0)}ms asrDec={pf.get('asrDecodeMsTotal', 0)}ms wait={pf.get('asrLockWaitMsTotal', 0)}ms qMax={pf.get('schedMaxWaitMs', 0)}ms | rss={pf.get('rssStartMb', 0)}->{pf.get('rssEndMb', 0)}MB | batt={pf.get('batteryStartSoc', -1)}->{pf.get('batteryEndSoc', -1)}% temp={pf.get('batteryTempStartC', -1)}->{pf.get('batteryTempEndC', -1)}C therm={pf.get('thermalStartLevel', -1)}->{pf.get('thermalEndLevel', -1)}")
        if (base := base_map.get(r["fileName"])):
            dp50 = p50 - (base.get("refSentenceP50LatencyMs") or base.get("turnP50LatencyMs") or 0)
            dp90 = p90 - (base.get("refSentenceP90LatencyMs") or base.get("turnP90LatencyMs") or 0)
            print(f"  delta vs baseline: WER {((r['wer'] or 0)-(base.get('wer') or 0))*100:+.1f}pp | DER {((r['der'] or 0)-(base.get('der') or 0))*100:+.1f}pp | SentP50 {dp50/1000:+.2f}s | SentP90 {dp90/1000:+.2f}s | MaxE2E {(r['maxE2eLatencyMs']-base.get('maxE2eLatencyMs',0))/1000:+.2f}s | MaxGap {r['maxPartialGapMs']-base.get('maxPartialGapMs',0):+d}ms")
        if getattr(args, "gate", False):
            gate_failures.extend(check_gates(r, args))

    if args.save_baseline:
        out_p = Path(args.save_baseline)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        snapshot = {
            "schemaVersion": SNAPSHOT_VERSION, "runId": run_id,
            "savedAtMs": int(time.time() * 1000), "results": rows,
            "gate": {"version": GATE_VERSION, "enabled": args.gate, "options": gate_options(args),
                     "passed": args.gate and not gate_failures, "failures": gate_failures},
        }
        out_p.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\n[score] Saved baseline snapshot -> {out_p}")
    if gate_failures:
        print("\n[GATE FAILED]\n" + "\n".join(f"  - {f}" for f in gate_failures))
        sys.exit(2)
    elif getattr(args, "gate", False):
        print("\n[GATE PASSED]")


def add_score_flags(p: argparse.ArgumentParser) -> None:
    for name, kw in [
        ("--metrics-dir", {"default": None}), ("--baseline", {"default": None}), ("--save-baseline", {"default": None}),
        ("--gate", {"action": "store_true"}), ("--gate-max-wer", {"type": float, "default": 0.04}),
        ("--gate-max-der", {"type": float, "default": 0.03}), ("--gate-max-p90-ms", {"type": int, "default": 5400}),
        ("--gate-max-e2e-ms", {"type": int, "default": 6000}), ("--gate-max-echoes", {"type": int, "default": 0}),
        ("--gate-max-backtracks", {"type": int, "default": 0}), ("--gate-max-tiny-slices", {"type": int, "default": 0}),
        ("--gate-max-untranslated", {"type": int, "default": 0}), ("--gate-max-card-inversions", {"type": int, "default": 0}),
        ("--gate-max-maxlen-cuts", {"type": int, "default": None}), ("--gate-max-same-spk-splits", {"type": int, "default": None}),
        ("--gate-max-dangling-rate", {"type": float, "default": None}), ("--gate-max-tts-gap-p90-ms", {"type": int, "default": None}),
        ("--gate-max-tts-underruns", {"type": int, "default": None}),
        ("--gate-require-speech", {"action": "store_true",
            "help": "Require audio and matching non-space text counts at translation and successful TTS synthesis."}),
        ("--gate-require-ref-boundaries", {"action": "store_true",
            "help": "With --gate, require identical normalized words and a turn break at every reference sentence end."}),
    ]:
        p.add_argument(name, **kw)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures-dir")
    add_score_flags(parser)
    cmd_score(parser.parse_args())
