"""Short feedback tones (earcons) for the voice loop.

Two cues mask the response latency and tell the user what the pipeline is
doing without a screen: a rising two-note when the wake word fires ("listening,
speak now") and a single lower note when a command is recognised and
processing begins ("got it, working"). Pre-rendered to int16 PCM at the
pipeline's sample rate so the player can speak them like any other audio.
"""

import math
import struct

from vanagent.voice.adapters import SAMPLE_RATE


def _note(freq: float, ms: int, volume: float = 0.25) -> bytes:
    """A sine note with a short raised-cosine fade in/out to avoid clicks."""
    n = int(SAMPLE_RATE * ms / 1000)
    fade = int(SAMPLE_RATE * 0.01)  # 10ms edges
    out = bytearray()
    for i in range(n):
        env = 1.0
        if i < fade:
            env = 0.5 - 0.5 * math.cos(math.pi * i / fade)
        elif i > n - fade:
            env = 0.5 - 0.5 * math.cos(math.pi * (n - i) / fade)
        sample = int(volume * env * 32767 * math.sin(2 * math.pi * freq * i / SAMPLE_RATE))
        out += struct.pack("<h", sample)
    return bytes(out)


# Rising G5 -> C6: "I'm listening, go." Lower C5: "got it, working."
LISTENING = _note(784, 80) + _note(1047, 110)
THINKING = _note(523, 150)
