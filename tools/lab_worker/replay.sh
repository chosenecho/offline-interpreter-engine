#!/usr/bin/env bash
# Runs inside a pc job. Keep reports in its unique directory for pc fetch.
set -euo pipefail
reports=$PWD
cd /opt/interpreter-lab
source_dir=${1:-baseline}
build_dir=${2:-build}
export LD_LIBRARY_PATH="$PWD/runtime"
{
    uname -srmo
    grep -m1 'model name' /proc/cpuinfo
    cmake --version
    c++ --version
    git -C llama rev-parse HEAD
    sha256sum runtime/libonnxruntime.so "$build_dir/interpreter_probe" "$source_dir/models/manifest.json" fixtures/*
    python3 - <<'PY'
import ctypes
ort = ctypes.CDLL("libonnxruntime.so")
class ApiBase(ctypes.Structure):
    _fields_ = [("get_api", ctypes.c_void_p), ("version", ctypes.CFUNCTYPE(ctypes.c_char_p))]
ort.OrtGetApiBase.restype = ctypes.POINTER(ApiBase)
print("ORT", ort.OrtGetApiBase().contents.version().decode())
PY
    python3 "$source_dir/tools/check_models.py" models --tts
} | tee "$reports/environment.txt"
for name in 01_single_speaker_talk 02_two_speaker_dialog; do
    "$build_dir/interpreter_probe" --models models --input "fixtures/$name.pcm" --target zh --tts --output "$reports/$name.metrics.json" >"$reports/$name.log" 2>&1
done
python3 "$source_dir/tools/score_replay.py" --metrics-dir "$reports" --fixtures-dir fixtures --save-baseline "$reports/scores.json" --gate --gate-require-speech
