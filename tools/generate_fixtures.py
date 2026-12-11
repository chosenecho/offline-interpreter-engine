#!/usr/bin/env python3
"""Generate Windows SAPI + FFmpeg replay fixtures without shipping audio."""
import argparse
import json
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

SAMPLE_RATE = 16000
BENCHMARK_SPECS: list[dict[str, Any]] = [
    {
        "stem": "01_single_speaker_talk",
        "description": "Single-speaker continuous English talk (5 sentences, tight 0.30-0.45s pauses)",
        "segments": [
            {"speaker": "A", "voice_style": "female", "pause_before_ms": 400, "text": "Harvard just released a new study on artificial intelligence in the workplace."},
            {"speaker": "A", "voice_style": "female", "pause_before_ms": 320, "text": "As an engineer, I was truly surprised by what the numbers showed."},
            {"speaker": "A", "voice_style": "female", "pause_before_ms": 360, "text": "According to Dr. Smith, productivity dropped by 3.5 percent when teams rushed adoption."},
            {"speaker": "A", "voice_style": "female", "pause_before_ms": 340, "text": "I distilled every ounce of research I could find into this short briefing."},
            {"speaker": "A", "voice_style": "female", "pause_before_ms": 320, "text": "So let us look closely at how these tools change our daily engineering workflow."},
        ],
    },
    {
        "stem": "02_two_speaker_dialog",
        "description": "Two-speaker alternating English dialog (6 turns, tight 0.35-0.50s handoffs)",
        "segments": [
            {"speaker": "A", "voice_style": "female", "pause_before_ms": 400, "text": "Good morning everyone. Let us review our quarterly latency numbers first."},
            {"speaker": "B", "voice_style": "male_shifted", "pause_before_ms": 420, "text": "Thanks for hosting. Our offline speech model is much faster after the latest update."},
            {"speaker": "A", "voice_style": "female", "pause_before_ms": 450, "text": "That is great news. Did we completely fix the prompt leak issue in the translator?"},
            {"speaker": "B", "voice_style": "male_shifted", "pause_before_ms": 400, "text": "Yes, switching to pure direct prompts removed every leaked header and boosted cache hits."},
            {"speaker": "A", "voice_style": "female", "pause_before_ms": 480, "text": "Perfect. Let us run the full benchmark suite on the phone before shipping."},
            {"speaker": "B", "voice_style": "male_shifted", "pause_before_ms": 420, "text": "Agreed. I will push the test recordings right now and check the final report."},
        ],
    },
]


def synthesize_clip_pcm(text: str, voice_style: str, tmp_dir: Path, idx: int) -> bytes:
    raw_wav, out_wav = tmp_dir / f"seg_{idx}_raw.wav", tmp_dir / f"seg_{idx}_16k.wav"
    escaped = text.replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'en*' } | Select-Object -First 1; "
        f"if ($v) {{ $s.SelectVoice($v.VoiceInfo.Name) }}; $s.Rate = 0; $s.SetOutputToWaveFile('{raw_wav}'); $s.Speak('{escaped}'); $s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    with wave.open(str(raw_wav), "rb") as wf:
        in_sr = wf.getframerate()
    trim = "silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:stop_duration=0.12:stop_threshold=-45dB"
    shift = f",asetrate={int(round(in_sr * 0.78))},atempo={1.0 / 0.78:.4f}" if voice_style == "male_shifted" else ""
    af = f"{trim}{shift},aresample={SAMPLE_RATE},volume=0.85"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_wav), "-af", af, "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(out_wav)], check=True)
    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == SAMPLE_RATE
        return wf.readframes(wf.getnframes())


def generate(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="replay_tts_") as td:
        tmp_dir = Path(td)
        for spec in BENCHMARK_SPECS:
            chunks, ref_sents, cursor = [], [], 0
            for idx, seg in enumerate(spec["segments"]):
                pause_n = int(round((seg["pause_before_ms"] / 1000.0) * SAMPLE_RATE))
                if pause_n > 0:
                    chunks.append(b"\x00\x00" * pause_n)
                    cursor += pause_n
                seg_pcm = synthesize_clip_pcm(seg["text"], seg["voice_style"], tmp_dir, idx)
                n_s = len(seg_pcm) // 2
                ref_sents.append({"idx": idx, "speaker": seg["speaker"], "text": seg["text"],
                                  "start_ms": int(round(cursor * 1000.0 / SAMPLE_RATE)),
                                  "end_ms": int(round((cursor + n_s) * 1000.0 / SAMPLE_RATE))})
                chunks.append(seg_pcm)
                cursor += n_s
            trail = int(round(0.6 * SAMPLE_RATE))
            chunks.append(b"\x00\x00" * trail)
            cursor += trail
            stem = spec["stem"]
            (directory / f"{stem}.pcm").write_bytes(b"".join(chunks))
            total_ms = int(round(cursor * 1000.0 / SAMPLE_RATE))
            ref = {"fileName": f"{stem}.pcm", "description": spec["description"], "sampleRate": SAMPLE_RATE,
                   "durationMs": total_ms, "expectedSpeakers": len({s["speaker"] for s in ref_sents}), "sentences": ref_sents}
            (directory / f"{stem}.ref.json").write_text(json.dumps(ref, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"[generate] {stem}.pcm: {total_ms / 1000.0:.2f}s, {len(ref_sents)} sentences -> {stem}.ref.json")



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    generate(parser.parse_args().directory)
