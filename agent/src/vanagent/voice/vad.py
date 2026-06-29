"""Energy-based voice activity detection on int16 little-endian frames.

Deliberately simple: end-of-speech only needs "has the speaker stopped",
and an RMS gate is transparent to tune in the van's acoustics.
"""

import math
import struct

# RMS over int16 samples; tune per mic (VANAGENT_VAD). 500 sits in the gap
# measured on the S330 in the van (U8c): noise floor maxes ~210, speech frames
# run 1400+, so 500 rejects ambient (incl. engine/road noise) without clipping
# speech.
DEFAULT_THRESHOLD = 500


def is_speech(frame: bytes, threshold: int = DEFAULT_THRESHOLD) -> bool:
    samples = struct.unpack(f"<{len(frame) // 2}h", frame)
    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    return rms >= threshold
