# Hy-MT3 CPU and ROCm comparison

Run from the engine checkout after tools/lab_worker stages the verified models and
two synthetic SAPI fixtures. Check the worker is idle or coordinate the queue.
Games take priority. Stop your own job with `pc stop ID` if needed.

~~~powershell
pc status
pc jobs
pc sync tools/lab_gpu
pc run 'mkdir -p /opt/interpreter-lab/gpu && cp /mnt/d/Compute/work/lab_gpu/compare.py /opt/interpreter-lab/gpu/ && /usr/bin/python3 /opt/interpreter-lab/gpu/compare.py'
pc state ID
pc logs ID
New-Item -ItemType Directory -Force out/lab_gpu | Out-Null
Push-Location out/lab_gpu
pc fetch ID
Pop-Location
~~~

The worker needs Python 3.11+ and its ROCm llama-server on PATH. Both runs use
the same binary, raw tokens of the direct Chinese translation prompt from
text_processing.cpp and translator_engine.cpp, greedy decoding, one slot and
disabled prompt caching. CPU disables devices. GPU requests 99 layers.
The script closes each loopback server before proceeding. Review cpu.log and
gpu.log to confirm model buffers and offloaded layers.

comparison.json includes both server commands without ephemeral credentials,
model SHA-256, source sentences, tokens, translations, timings and a summary.
Each backend first warms up with one discarded request, then translates the
same 11 reference sentences three times in order. Speedup divides total CPU
wall time by total GPU wall time across the 33 completion requests. Wall time
includes local HTTP and response decoding, excludes tokenization, startup and
warmup. Exact compares decoded strings including whitespace. Stable sources
counts sentences with identical outputs over the three repetitions.

This isolates translation on synthetic reference text. It does not measure
ASR, TTS, full pipeline latency, translation quality or device performance.
The standalone worker binary is separate from the pinned SDK build.
