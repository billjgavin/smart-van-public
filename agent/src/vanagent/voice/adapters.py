"""Real component adapters: openWakeWord, faster-whisper, Piper, sounddevice.

Thin by design — all logic lives in the pipeline state machine, which is
tested with fakes. These imports are lazy so the core suite runs without
the [voice] extra installed; verify the adapters on the Orin.
"""

import os
import sys

SAMPLE_RATE = 16_000


class OpenWakeWord:
    def __init__(self, model: str = "hey_jarvis", threshold: float = 0.5):
        import numpy as np
        import openwakeword
        from openwakeword.model import Model

        self._np = np
        # A bare name (e.g. "hey_jarvis") resolves to the bundled ONNX model;
        # an existing path is passed straight through. The pre-trained weights
        # are not shipped with the wheel — run `openwakeword.utils.download_models()`
        # once on the device (see deploy/README.md).
        if not os.path.exists(model):
            bundled = os.path.join(
                os.path.dirname(openwakeword.__file__), "resources", "models", f"{model}_v0.1.onnx"
            )
            model = bundled if os.path.exists(bundled) else model
        # The constructor signature changed across openWakeWord versions and the
        # dev laptop and the Orin run different ones. Newer builds (>=0.6) take
        # `wakeword_models` and default `inference_framework` to tflite, rejecting
        # an .onnx path unless told the framework; older builds take
        # `wakeword_model_paths` and infer the framework from the extension.
        # Signature inspection can't tell them apart — >=0.6 wraps __init__ in a
        # keyword-shim decorator that flattens the signature to (*args, **kwargs)
        # — so detect that decorator (`re_arg`) directly as the version marker.
        import openwakeword.utils

        if hasattr(openwakeword.utils, "re_arg"):
            framework = "tflite" if model.endswith(".tflite") else "onnx"
            self._model = Model(wakeword_models=[model], inference_framework=framework)
        else:
            self._model = Model(wakeword_model_paths=[model])
        # predict() keys by the model's filename stem (e.g. "hey_jarvis_v0.1"),
        # not the friendly name — read the real key back rather than guessing it.
        self._key = next(iter(self._model.models))
        self.threshold = threshold

    def detect(self, frame: bytes) -> bool:
        audio = self._np.frombuffer(frame, dtype=self._np.int16)
        score = self._model.predict(audio)[self._key]
        return score >= self.threshold

    def reset(self) -> None:
        # Clear the rolling prediction + feature buffers. Called after we play
        # our own audio so the reply's tail can't bridge into a false wake.
        self._model.reset()


class WhisperTranscriber:
    def __init__(self, model: str = "base.en", device: str | None = None):
        import numpy as np
        from faster_whisper import WhisperModel

        self._np = np
        # Default to CPU int8: it needs no CUDA libs (libcublas) and keeps the
        # Orin's scarce GPU memory for Qwen. Override with VANAGENT_ASR_DEVICE=cuda.
        device = device or os.environ.get("VANAGENT_ASR_DEVICE", "cpu")
        self._model = WhisperModel(model, device=device, compute_type="int8")

    def transcribe(self, audio: bytes) -> str:
        pcm = self._np.frombuffer(audio, dtype=self._np.int16).astype("float32") / 32768.0
        segments, _ = self._model.transcribe(pcm, language="en")
        return " ".join(segment.text.strip() for segment in segments)


class PiperSynthesizer:
    # Voices cache here; first use downloads the ~63MB model + config.
    VOICE_DIR = os.path.join(os.path.expanduser("~"), ".cache", "piper-voices")

    def __init__(self, voice: str = "en_GB-alba-medium"):
        from piper import PiperVoice

        # Accept a friendly voice name or a direct .onnx path. PiperVoice.load
        # wants the .onnx file (config is the sibling .onnx.json); it does not
        # resolve names, so fetch the model on first use if it isn't cached.
        if voice.endswith(".onnx"):
            model_path = voice
        else:
            model_path = os.path.join(self.VOICE_DIR, f"{voice}.onnx")
            if not os.path.exists(model_path):
                import subprocess

                os.makedirs(self.VOICE_DIR, exist_ok=True)
                subprocess.run(
                    [sys.executable, "-m", "piper.download_voices", voice,
                     "--download-dir", self.VOICE_DIR],
                    check=True,
                )
        self._voice = PiperVoice.load(model_path)
        # The player must play back at the voice's own rate, not the 16 kHz
        # capture rate — a medium voice is 22.05 kHz, and playing it at 16 kHz
        # drops the reply ~27% in pitch and speed.
        self.sample_rate = self._voice.config.sample_rate

    def synthesize(self, text: str) -> bytes:
        return b"".join(chunk.audio_int16_bytes for chunk in self._voice.synthesize(text))


class SoundDeviceIO:
    """Microphone frames in, int16 PCM playback out (PowerConf S330)."""

    def __init__(self, frame_ms: int = 80):
        import numpy as np
        import sounddevice as sd

        self._np = np
        self._sd = sd
        self.frame_samples = SAMPLE_RATE * frame_ms // 1000

    def frames(self):
        import queue

        frame_queue: queue.Queue[bytes] = queue.Queue()

        def callback(indata, _frames, _time, _status):
            frame_queue.put(bytes(indata))

        with self._sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=self.frame_samples,
            dtype="int16",
            channels=1,
            callback=callback,
        ):
            while True:
                yield frame_queue.get()

    def play(self, audio: bytes, rate: int = SAMPLE_RATE) -> None:
        # Caller supplies the audio's true rate: SAMPLE_RATE for earcons (rendered
        # at the capture rate), the voice's own rate for a synthesized reply.
        self._sd.play(self._np.frombuffer(audio, dtype="int16"), rate, blocking=True)
