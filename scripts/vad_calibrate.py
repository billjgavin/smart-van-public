"""Measure per-frame RMS through the capture device, to pick a VAD threshold.

Records a fixed window at the same frame geometry the pipeline uses (16 kHz,
80 ms int16 mono) and prints the RMS distribution. Run it once staying silent
to find the noise floor, once while speaking a command to find the speech band;
the threshold goes between the two.

    python scripts/vad_calibrate.py 5 "silence"
    python scripts/vad_calibrate.py 5 "speech"
"""

import math
import struct
import sys

SAMPLE_RATE = 16_000
FRAME_MS = 80
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000


def rms(frame: bytes) -> float:
    samples = struct.unpack(f"<{len(frame) // 2}h", frame)
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def pct(values, p):
    if not values:
        return 0.0
    i = max(0, min(len(values) - 1, round(p / 100 * (len(values) - 1))))
    return sorted(values)[i]


def main() -> None:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 5.0
    label = sys.argv[2] if len(sys.argv) > 2 else "sample"

    import sounddevice as sd

    n_frames = int(seconds * 1000 / FRAME_MS)
    print(f"[{label}] recording {seconds:.0f}s ({n_frames} frames of {FRAME_MS}ms)...")
    recording = sd.rec(
        FRAME_SAMPLES * n_frames, samplerate=SAMPLE_RATE, channels=1, dtype="int16"
    )
    sd.wait()
    raw = recording.tobytes()

    values = [
        rms(raw[i * FRAME_SAMPLES * 2 : (i + 1) * FRAME_SAMPLES * 2])
        for i in range(n_frames)
    ]
    print(
        f"[{label}] RMS  min={min(values):6.0f}  p50={pct(values, 50):6.0f}  "
        f"p90={pct(values, 90):6.0f}  p95={pct(values, 95):6.0f}  "
        f"max={max(values):6.0f}"
    )
    # tiny histogram so the floor vs. speech band is visible at a glance
    buckets = [0] * 10
    hi = max(max(values), 1)
    for v in values:
        buckets[min(9, int(v / hi * 10))] += 1
    for b, count in enumerate(buckets):
        lo = int(b / 10 * hi)
        print(f"  {lo:5.0f}+ | {'#' * count}")


if __name__ == "__main__":
    main()
