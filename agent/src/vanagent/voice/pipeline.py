"""Voice interaction state machine: idle → listening → thinking → speaking.

Components are injected (wake detector, transcriber, agent, synthesizer,
player) so the machine is fully testable with fakes; real adapters live in
the sibling modules and are wired up in __main__.
"""

import logging
import time
from enum import Enum, auto

from vanagent.voice.adapters import SAMPLE_RATE
from vanagent.voice.vad import is_speech

log = logging.getLogger(__name__)


class State(Enum):
    IDLE = auto()
    LISTENING = auto()


class VoicePipeline:
    def __init__(
        self,
        wake,
        transcriber,
        agent,
        synthesizer,
        player,
        silence_frames: int = 14,
        max_listen_frames: int = 1500,
        vad_threshold: int | None = None,
        bus=None,
        wake_sound: bytes | None = None,
        thinking_sound: bytes | None = None,
        clock=time.monotonic,
    ):
        # Injectable monotonic clock so the half-duplex guard is testable.
        self._clock = clock
        self.wake = wake
        self.transcriber = transcriber
        self.agent = agent
        self.synthesizer = synthesizer
        self.player = player
        # Optional: when set, each exchange is published so the dashboard can
        # show what was heard and how the agent replied (R5/R8 feedback surface).
        self.bus = bus
        # Optional feedback tones: played on wake ("listening") and when a
        # command is recognised ("thinking"). They mask latency and stand in for
        # an on-screen prompt. Left None in tests so the fakes stay assertable.
        self.wake_sound = wake_sound
        self.thinking_sound = thinking_sound
        # Half-duplex guard: wall-clock instant before which mic frames are
        # ignored, set just after each playback. While we play (blocking), the
        # mic keeps queueing frames full of our own audio echoing back; that
        # backlog floods in the moment playback ends and otherwise re-triggers
        # the wake word / gets captured as a phantom utterance.
        self._deaf_until = 0.0
        self.silence_frames = silence_frames
        self.max_listen_frames = max_listen_frames
        self.vad_threshold = vad_threshold
        self.state = State.IDLE
        self._reset_capture()

    def _reset_capture(self) -> None:
        self._captured: list[bytes] = []
        self._silence_run = 0
        self._heard_speech = False

    def push_to_talk(self) -> None:
        self.state = State.LISTENING
        self._reset_capture()

    def _play(self, audio: bytes, guard: float = 0.4, rate: int = SAMPLE_RATE) -> None:
        """Play audio at its true sample rate (earcons at the capture rate, a
        spoken reply at the voice's rate), then deafen briefly so the echo
        backlog is dropped, and clear the wake model's buffer so the played
        audio can't bridge into a false wake when listening resumes."""
        self.player.play(audio, rate)
        self._deaf_until = self._clock() + guard
        reset = getattr(self.wake, "reset", None)
        if reset:
            reset()

    def process(self, frame: bytes) -> None:
        # Drop the burst of self-echo frames that queued during playback.
        if self._clock() < self._deaf_until:
            return

        if self.state is State.IDLE:
            if self.wake.detect(frame):
                log.info("wake word detected")
                if self.wake_sound:
                    # Short guard: the user speaks right after this cue, so don't
                    # deafen long enough to clip the start of their command.
                    self._play(self.wake_sound, guard=0.2)
                self.state = State.LISTENING
                self._reset_capture()
            return

        # LISTENING
        self._captured.append(frame)
        speech = (
            is_speech(frame, self.vad_threshold) if self.vad_threshold else is_speech(frame)
        )
        if speech:
            self._heard_speech = True
            self._silence_run = 0
        else:
            self._silence_run += 1

        timed_out = len(self._captured) >= self.max_listen_frames and not self._heard_speech
        utterance_done = self._heard_speech and self._silence_run >= self.silence_frames
        gave_up = not self._heard_speech and self._silence_run >= self.max_listen_frames

        if timed_out or gave_up:
            log.info("no speech after wake; returning to idle")
            self.state = State.IDLE
            self._reset_capture()
            return
        if utterance_done:
            self._respond(b"".join(self._captured))

    def _respond(self, audio: bytes) -> None:
        self.state = State.IDLE
        self._reset_capture()
        # Immediate "got it" cue before the slow stages (ASR + LLM) run, so the
        # user isn't left wondering during the few seconds before the reply.
        if self.thinking_sound:
            self._play(self.thinking_sound)
        t0 = self._clock()
        text = self.transcriber.transcribe(audio)
        t_asr = self._clock()
        if not text.strip():
            return
        log.info("heard: %s", text)
        self._publish("voice/transcription", text)
        reply = self.agent.respond(text)
        t_agent = time.monotonic()
        log.info("reply: %s", reply)
        self._publish("voice/reply", reply)
        audio_out = self.synthesizer.synthesize(reply)
        t_tts = self._clock()
        # Longer guard after a spoken reply than after a chirp: the reply is
        # louder and its room reverb tail lingers past the short chirp guard.
        # Play at the voice's own rate, not the 16 kHz capture rate.
        self._play(audio_out, guard=0.6, rate=self.synthesizer.sample_rate)
        # Per-stage timing so we can see where the response latency goes
        # (ASR on CPU vs. the LLM round-trips vs. TTS synthesis).
        log.info(
            "timing: asr=%.2fs agent=%.2fs tts=%.2fs play=%.2fs total=%.2fs",
            t_asr - t0, t_agent - t_asr, t_tts - t_agent,
            self._clock() - t_tts, self._clock() - t0,
        )

    def _publish(self, topic: str, text: str) -> None:
        if self.bus is not None:
            self.bus.publish(topic, {"text": text, "ts": time.time()}, retain=True)
