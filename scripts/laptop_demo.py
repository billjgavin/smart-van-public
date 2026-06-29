"""Laptop demo: web dashboard + voice agent in ONE process, sharing state.

On the van these are two systemd services talking over MQTT. On the laptop we
wire them to a single InMemoryBus and a single FakeLight registry, so the voice
agent and the dashboard act on the same lights and the same voice topics — no
broker required. The web server runs in a background thread; the voice loop owns
the main thread so Ctrl-C and push-to-talk (Enter) work.

    .venv/bin/python scripts/laptop_demo.py

Then open http://localhost:8000 — say "hey jarvis <command>" or press Enter to
talk. What you say and what the agent replies show up in the dashboard's Voice
panel; light changes show in the Lights panel.

Env knobs: VANCAM_URL (embed a go2rtc stream), VANAGENT_MODEL, VANAGENT_WAKE,
VANAGENT_VAD (RMS speech threshold — lower if it never hears your command).
"""

import logging
import os
import sys
import threading

import uvicorn

from vancore.bus import InMemoryBus
from vancore.devices import Registry

from vanweb.app import create_app
from vanweb.demo import DemoGPS, start_demo_telemetry


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    bus = InMemoryBus()
    registry = Registry.from_config(
        {"devices": [{"name": "spots", "driver": "fake"}, {"name": "bed", "driver": "fake"}]}
    )
    start_demo_telemetry(bus)
    app = create_app(bus, registry, DemoGPS(), os.environ.get("VANCAM_URL"))

    # web server in a daemon thread; signal handling stays with the main thread
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=8000, log_level="warning"))
    server.install_signal_handlers = lambda: None
    threading.Thread(target=server.run, daemon=True).start()

    # voice loop in the main thread, sharing the same bus + registry
    from vanagent.agent import Agent
    from vanagent.llm import OllamaClient
    from vanagent.voice.adapters import (
        OpenWakeWord,
        PiperSynthesizer,
        SoundDeviceIO,
        WhisperTranscriber,
    )
    from vanagent.voice.pipeline import VoicePipeline

    audio = SoundDeviceIO()
    vad = int(os.environ["VANAGENT_VAD"]) if os.environ.get("VANAGENT_VAD") else None
    pipeline = VoicePipeline(
        wake=OpenWakeWord(os.environ.get("VANAGENT_WAKE", "hey_jarvis")),
        transcriber=WhisperTranscriber(os.environ.get("VANAGENT_ASR", "base.en")),
        agent=Agent(llm=OllamaClient(os.environ.get("VANAGENT_MODEL", "gemma4:e2b")), registry=registry),
        synthesizer=PiperSynthesizer(os.environ.get("VANAGENT_VOICE", "en_GB-alba-medium")),
        player=audio,
        bus=bus,
        vad_threshold=vad,
    )

    def watch_stdin():
        for _ in sys.stdin:
            print("[push-to-talk] listening…")
            pipeline.push_to_talk()

    threading.Thread(target=watch_stdin, daemon=True).start()

    print("dashboard: http://localhost:8000  |  say 'hey jarvis <cmd>' or press Enter to talk (ctrl-c to quit)")
    for frame in audio.frames():
        pipeline.process(frame)


if __name__ == "__main__":
    main()
