"""Energy VAD: speech/silence classification on int16 frames."""

from vanagent.voice.vad import is_speech

LOUD = b"\x00\x40" * 160
QUIET = b"\x05\x00" * 160
ZERO = b"\x00\x00" * 160


def test_loud_frame_is_speech():
    assert is_speech(LOUD) is True


def test_zero_frame_is_not_speech():
    assert is_speech(ZERO) is False


def test_quiet_frame_below_threshold_is_not_speech():
    assert is_speech(QUIET) is False


def test_threshold_is_adjustable():
    assert is_speech(QUIET, threshold=1) is True
