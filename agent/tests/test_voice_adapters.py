"""Real voice-adapter smoke test (runs where the [voice] extra is installed).

Skipped unless openwakeword/faster-whisper/piper import — the laptop core
suite stays green without the extra. These lock in three fixes found when the
adapters were first run on real hardware (they had only ever been stubbed):

  - openWakeWord: new API takes wakeword_model_paths (file paths), not
    wakeword_models (names); predict() keys by the model's filename stem.
  - Piper: load() needs a .onnx path, not a voice name — fetch on first use.
  - faster-whisper: must pin device=cpu or ctranslate2 tries to load libcublas.
"""

import pytest

pytest.importorskip("openwakeword")
pytest.importorskip("faster_whisper")
pytest.importorskip("piper")

from vanagent.voice.adapters import (  # noqa: E402
    OpenWakeWord,
    PiperSynthesizer,
    WhisperTranscriber,
)


def test_wake_word_resolves_bundled_name_and_reads_back_its_key():
    wake = OpenWakeWord("hey_jarvis")
    # the friendly name resolved to the bundled ONNX whose stem is the predict key
    assert wake._key.startswith("hey_jarvis")
    # silence is not the wake word, and detect() must not KeyError on the lookup
    assert wake.detect(b"\x00" * 2560) is False


def test_tts_then_asr_round_trips_a_phrase():
    # Piper synthesizes by friendly name (downloaded/cached), Whisper reads it
    # back on CPU — exercises both the path-resolution and the device fixes.
    spoken = PiperSynthesizer("en_GB-alba-medium").synthesize("turn the lights down low")
    assert len(spoken) > 0
    heard = WhisperTranscriber("base.en").transcribe(spoken).lower()
    # Assert the stable content word only: the point is that TTS audio decodes
    # back to recognizable speech, not exact phrase recovery — base.en
    # intermittently drops the unstressed "down low" tail, which made this flaky.
    assert "lights" in heard


def test_piper_exposes_its_native_sample_rate():
    # The player must play the reply at the voice's own rate; a medium Piper
    # voice is 22.05 kHz, not the 16 kHz capture/earcon rate.
    tts = PiperSynthesizer("en_GB-alba-medium")
    assert tts.sample_rate == 22050


def test_sounddevice_play_forwards_the_sample_rate():
    # play() must hand sounddevice the audio's true rate (default = capture rate
    # for earcons; the voice rate for a spoken reply), not a hardcoded 16 kHz.
    import types

    from vanagent.voice.adapters import SAMPLE_RATE, SoundDeviceIO

    io = SoundDeviceIO()
    rates = []
    io._sd = types.SimpleNamespace(play=lambda data, rate, blocking: rates.append(rate))
    io.play(b"\x00\x00" * 8)                # default: capture rate (earcons)
    io.play(b"\x00\x00" * 8, rate=22050)    # explicit: the voice's rate
    assert rates == [SAMPLE_RATE, 22050]
