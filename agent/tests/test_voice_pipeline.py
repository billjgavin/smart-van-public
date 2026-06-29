"""Voice pipeline state machine with fake components — no ML deps, no audio
hardware. Real adapters are exercised by the on-device suite."""

import pytest

from vanagent.voice.adapters import SAMPLE_RATE
from vanagent.voice.pipeline import State, VoicePipeline

SPEECH = b"\x00\x40" * 160  # loud int16 frame
SILENCE = b"\x00\x00" * 160


class FakeWake:
    def __init__(self, trigger_on: int):
        self.trigger_on = trigger_on
        self.seen = 0
        self.resets = 0

    def detect(self, frame: bytes) -> bool:
        self.seen += 1
        return self.seen == self.trigger_on

    def reset(self) -> None:
        self.resets += 1


class FakeTranscriber:
    def __init__(self, text="turn the lights on"):
        self.text = text
        self.audio = None

    def transcribe(self, audio: bytes) -> str:
        self.audio = audio
        return self.text


class FakeAgent:
    def __init__(self):
        self.heard = []

    def respond(self, text: str) -> str:
        self.heard.append(text)
        return "done"


class FakeSynth:
    sample_rate = 22050  # a real TTS voice (Piper medium) is 22.05 kHz, not 16 kHz

    def synthesize(self, text: str) -> bytes:
        return f"AUDIO:{text}".encode()


class FakePlayer:
    def __init__(self):
        self.played = []
        self.rates = []

    def play(self, audio: bytes, rate: int = SAMPLE_RATE) -> None:
        self.played.append(audio)
        self.rates.append(rate)


@pytest.fixture
def parts():
    return {
        "wake": FakeWake(trigger_on=2),
        "transcriber": FakeTranscriber(),
        "agent": FakeAgent(),
        "synthesizer": FakeSynth(),
        "player": FakePlayer(),
    }


@pytest.fixture
def pipeline(parts):
    return VoicePipeline(**parts, silence_frames=3)


def test_starts_idle(pipeline):
    assert pipeline.state is State.IDLE


def test_wake_word_enters_listening(pipeline):
    pipeline.process(SPEECH)  # frame 1: no trigger
    assert pipeline.state is State.IDLE
    pipeline.process(SPEECH)  # frame 2: trigger
    assert pipeline.state is State.LISTENING


def test_non_wake_audio_never_reaches_agent(pipeline, parts):
    for _ in range(10):
        pipeline.process(SILENCE)
    assert parts["agent"].heard == []


def test_full_interaction_flows_through_to_spoken_reply(pipeline, parts):
    pipeline.process(SPEECH)
    pipeline.process(SPEECH)  # wake
    for _ in range(4):
        pipeline.process(SPEECH)  # utterance
    for _ in range(3):
        pipeline.process(SILENCE)  # end-of-speech
    assert parts["agent"].heard == ["turn the lights on"]
    assert parts["player"].played == [b"AUDIO:done"]
    assert parts["transcriber"].audio  # got the captured utterance
    assert pipeline.state is State.IDLE


def test_reply_plays_at_synth_rate_while_earcons_play_at_capture_rate(parts):
    # The TTS voice is 22.05 kHz but the earcons are rendered at the 16 kHz
    # capture rate. Each must play at its own rate, or the spoken reply comes
    # out pitch-shifted and slow (the bug found in local voice testing).
    parts["synthesizer"].sample_rate = 22050
    pipeline = VoicePipeline(**parts, silence_frames=3, thinking_sound=b"THINK")
    pipeline.push_to_talk()
    for _ in range(2):
        pipeline.process(SPEECH)  # utterance
    for _ in range(3):
        pipeline.process(SILENCE)  # THINK at capture rate, then reply at voice rate
    assert parts["player"].played == [b"THINK", b"AUDIO:done"]
    assert parts["player"].rates == [SAMPLE_RATE, 22050]


def test_silence_only_after_wake_times_out_without_agent_call(parts):
    pipeline = VoicePipeline(**parts, silence_frames=3, max_listen_frames=8)
    pipeline.process(SPEECH)
    pipeline.process(SPEECH)  # wake
    for _ in range(10):
        pipeline.process(SILENCE)
    assert parts["agent"].heard == []
    assert pipeline.state is State.IDLE


def test_push_to_talk_skips_wake_word(pipeline, parts):
    pipeline.push_to_talk()
    assert pipeline.state is State.LISTENING
    for _ in range(2):
        pipeline.process(SPEECH)
    for _ in range(3):
        pipeline.process(SILENCE)
    assert parts["agent"].heard == ["turn the lights on"]


def test_publishes_transcription_and_reply_to_bus(parts):
    from vancore.bus import InMemoryBus

    bus = InMemoryBus()
    pipeline = VoicePipeline(**parts, silence_frames=3, bus=bus)
    pipeline.push_to_talk()
    for _ in range(2):
        pipeline.process(SPEECH)
    for _ in range(3):
        pipeline.process(SILENCE)
    assert bus.latest("voice/transcription")["text"] == "turn the lights on"
    assert bus.latest("voice/reply")["text"] == "done"
    # both carry a timestamp so the dashboard can show how fresh the exchange is
    assert "ts" in bus.latest("voice/transcription")
    assert "ts" in bus.latest("voice/reply")


def test_wake_sound_plays_on_wake(parts):
    pipeline = VoicePipeline(**parts, silence_frames=3, wake_sound=b"CHIRP")
    pipeline.process(SPEECH)  # frame 1: no trigger
    assert parts["player"].played == []
    pipeline.process(SPEECH)  # frame 2: wake fires
    assert parts["player"].played == [b"CHIRP"]


def test_thinking_sound_plays_before_the_reply(parts):
    pipeline = VoicePipeline(**parts, silence_frames=3, thinking_sound=b"THINK")
    pipeline.push_to_talk()
    for _ in range(2):
        pipeline.process(SPEECH)
    for _ in range(3):
        pipeline.process(SILENCE)
    # the "got it" cue lands first, the spoken reply after the slow stages
    assert parts["player"].played == [b"THINK", b"AUDIO:done"]


def test_deafens_after_playback_then_resumes(parts):
    # The half-duplex guard drops the self-echo backlog that floods in right
    # after playback, then listening resumes once the guard elapses.
    clock = {"t": 100.0}
    pipeline = VoicePipeline(
        **parts, silence_frames=3, wake_sound=b"CHIRP", clock=lambda: clock["t"]
    )
    pipeline.process(SPEECH)  # frame 1: no trigger
    pipeline.process(SPEECH)  # frame 2: wake fires, chirp played, now deaf 0.2s
    assert pipeline.state is State.LISTENING
    assert parts["player"].played == [b"CHIRP"]

    # within the guard window: frames are echo, dropped (nothing captured)
    pipeline.process(SPEECH)
    assert pipeline._captured == []

    # past the guard: real speech is captured again
    clock["t"] = 100.5
    pipeline.process(SPEECH)
    assert pipeline._captured == [SPEECH]


def test_reply_echo_does_not_retrigger_wake(parts):
    clock = {"t": 0.0}
    pipeline = VoicePipeline(**parts, silence_frames=3, clock=lambda: clock["t"])
    pipeline._play(b"REPLY")  # reply playback leaves us deaf for the guard window

    pipeline.process(SPEECH)  # echo of the reply — must not re-fire the wake word
    pipeline.process(SPEECH)
    assert pipeline.state is State.IDLE
    assert parts["agent"].heard == []


def test_playback_resets_the_wake_buffer(parts):
    # After playing our own audio, the wake model's rolling buffer is cleared so
    # the reply's tail can't accumulate into a false wake.
    pipeline = VoicePipeline(**parts, silence_frames=3)
    assert parts["wake"].resets == 0
    pipeline._play(b"REPLY")
    assert parts["wake"].resets == 1


def test_no_bus_is_fine(parts):
    # bus is optional — standalone voice with no dashboard must still work
    pipeline = VoicePipeline(**parts, silence_frames=3)  # no bus
    pipeline.push_to_talk()
    for _ in range(2):
        pipeline.process(SPEECH)
    for _ in range(3):
        pipeline.process(SILENCE)
    assert parts["player"].played == [b"AUDIO:done"]
