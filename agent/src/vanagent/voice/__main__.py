"""Run the full voice loop on the Orin.

    python -m vanagent.voice [config.yaml]

Requires the [voice] extra and a local Ollama. Enter on stdin = push-to-talk.
"""

import logging
import os
import sys
import threading

from vancore.devices import Registry

from vanagent.agent import Agent
from vanagent.llm import OllamaClient
from vanagent.procedural import ProceduralStore, default_db_path
from vanagent.voice.adapters import (
    OpenWakeWord,
    PiperSynthesizer,
    SoundDeviceIO,
    WhisperTranscriber,
)
from vanagent.voice.earcons import LISTENING, THINKING
from vanagent.voice.pipeline import VoicePipeline


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    bus = None
    config: dict = {}
    if len(sys.argv) > 1:
        import yaml

        from vancore.bus import MqttBus

        config = yaml.safe_load(open(sys.argv[1]))
        registry = Registry.from_config(config)
        # publish each exchange to MQTT so the web service can show it (R8)
        bus = MqttBus(config.get("mqtt", {}).get("host", "localhost"))
    else:
        registry = Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})

    # GPS for the location-aware lookups (U5/KTD5). Reuse the web package's
    # RUT955Client on the Orin (same source the dashboard reads), else the demo
    # client. Imported here at the composition root only — the agent's tool layer
    # is duck-typed on .location(), so vanagent never hard-depends on vanweb.
    from vanagent.lookups import Lookups
    from vanweb.demo import DemoGPS
    from vanweb.gps import RUT955Client

    rut = config.get("rut955")
    gps = RUT955Client(rut["host"], rut.get("ssh_user", "root")) if rut else DemoGPS()
    lookups = Lookups(gps=gps)

    # Endpointing knobs are env-overridable so they can be tuned live on the
    # Orin without a redeploy (see U8c VAD calibration). VANAGENT_VAD is the RMS
    # speech threshold; VANAGENT_SILENCE is how many 80ms silent frames end a turn.
    vad_threshold = int(os.environ["VANAGENT_VAD"]) if "VANAGENT_VAD" in os.environ else None
    silence_frames = int(os.environ.get("VANAGENT_SILENCE", 14))
    wake_threshold = float(os.environ.get("VANAGENT_WAKE_THRESHOLD", 0.5))

    # Persist learned procedures at the gitignored on-device data path so they
    # survive restarts and Orin reflashes (KTD4); dev/tests default to :memory:.
    procedural = ProceduralStore(path=default_db_path())

    audio = SoundDeviceIO()
    pipeline = VoicePipeline(
        wake=OpenWakeWord(os.environ.get("VANAGENT_WAKE", "hey_jarvis"), threshold=wake_threshold),
        transcriber=WhisperTranscriber(os.environ.get("VANAGENT_ASR", "base.en")),
        agent=Agent(
            llm=OllamaClient(os.environ.get("VANAGENT_MODEL", "gemma4:e2b")),
            registry=registry,
            procedural=procedural,
            lookups=lookups,
        ),
        synthesizer=PiperSynthesizer(os.environ.get("VANAGENT_VOICE", "en_GB-alba-medium")),
        player=audio,
        vad_threshold=vad_threshold,
        silence_frames=silence_frames,
        bus=bus,
        wake_sound=LISTENING,
        thinking_sound=THINKING,
    )

    def watch_stdin():
        for _ in sys.stdin:
            print("[push-to-talk]")
            pipeline.push_to_talk()

    threading.Thread(target=watch_stdin, daemon=True).start()
    print("listening (enter = push-to-talk, ctrl-c to exit)")
    for frame in audio.frames():
        pipeline.process(frame)


if __name__ == "__main__":
    main()
