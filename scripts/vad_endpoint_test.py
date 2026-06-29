"""Validate VAD endpointing live, isolated from ASR/LLM/TTS.

Runs the real mic through the real is_speech() gate with the pipeline's
silence_frames logic, and reports how the turn was captured: when speech
started, when it last heard speech, when it decided the turn was over, and
how long the tail was. Speak one command after it says "listening".

    VANAGENT_VAD=500 VANAGENT_SILENCE=14 python scripts/vad_endpoint_test.py
"""

import os
import time

from vanagent.voice.adapters import SoundDeviceIO
from vanagent.voice.vad import is_speech

THRESHOLD = int(os.environ.get("VANAGENT_VAD", 500))
SILENCE_FRAMES = int(os.environ.get("VANAGENT_SILENCE", 14))
FRAME_MS = 80


def main() -> None:
    print(f"threshold={THRESHOLD}  silence_frames={SILENCE_FRAMES} "
          f"({SILENCE_FRAMES * FRAME_MS}ms tail)")
    print("listening — speak one command...")

    io = SoundDeviceIO(frame_ms=FRAME_MS)
    captured = 0
    silence_run = 0
    heard = False
    t_first = t_last = None

    for frame in io.frames():
        captured += 1
        now = time.monotonic()
        if is_speech(frame, THRESHOLD):
            if not heard:
                t_first = now
                print("  speech started")
            heard = True
            t_last = now
            silence_run = 0
        else:
            silence_run += 1

        if heard and silence_run >= SILENCE_FRAMES:
            t_end = now
            captured_s = captured * FRAME_MS / 1000
            tail_s = t_end - t_last
            speech_s = t_last - t_first
            print(f"  endpointed.")
            print(f"  speech duration : {speech_s:5.2f}s")
            print(f"  silence tail    : {tail_s:5.2f}s")
            print(f"  total captured  : {captured_s:5.2f}s ({captured} frames)")
            return


if __name__ == "__main__":
    main()
