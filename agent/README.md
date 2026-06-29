# vanagent

A local voice agent for a camper van, running entirely on a Jetson Orin Nano —
no cloud round-trips. A quantized Gemma model (`gemma4:e2b`, served by Ollama) handles
conversation and tool calling; tools act on the van's devices through a small
capability-based device layer ([`vancore`](../core/)).

```
"hey van, turn the lights down low"
   wake word (openWakeWord)
 → speech-to-text (faster-whisper)
 → Gemma decides: tool call control_lights(action="dim", level=20)
 → device layer → Shelly dimmer → spotlights dim
 → "Lights at twenty percent." (Piper TTS)
```

## Design

- **`llm.py`** — the LLM seam. The agent depends on a 3-line protocol
  (`chat(messages, tools) -> Reply`); `OllamaClient` is the only production
  implementation. Tests script a stub, so the whole agent loop is tested
  deterministically with zero model inference.
- **`tools.py`** — tool definitions and dispatch. Device failures return as
  strings for the model to relay ("the lights aren't responding") rather than
  exceptions — a broken dimmer must never crash the conversation.
- **`agent.py`** — the loop: append user text, let the model call tools (bounded
  rounds), feed results back, return the final utterance. Replies are written
  for speech: short, plain, no markup.
- **`voice/`** — wake word → ASR → agent → TTS state machine, verified on the
  Orin through a PowerConf S330 (U8c). Adapters are thin (openWakeWord,
  faster-whisper, Piper, sounddevice); all logic lives in the pipeline, tested
  off-hardware with fixture WAVs. Each exchange is optionally published to MQTT
  (`voice/transcription`, `voice/reply`) so the dashboard can show it.

## Testing philosophy

Everything that can be tested off-hardware, is. The unit suite runs in well
under a second with no Ollama, no audio devices, and no van:

- agent loop and history against a **scripted stub LLM**
- tools against the device layer's **FakeLight**
- voice state machine against **fixture WAVs** (the hardware adapters stay thin)

On-device behavior is covered by a marked smoke suite (`VANAGENT_OLLAMA=1
pytest agent/tests/test_agent_ollama.py -s`), which doubles as the model
sizing spike — it prints round-trip latency for the chosen model.

## Running

```bash
pip install -e core/ -e agent/
python -m vanagent              # text chat with a fake light
VANAGENT_MODEL=gemma4:e2b python -m vanagent config/van.yaml
```

## Model sizing (Orin Nano 8GB)

Settled by the on-device spike (U8b, 2026-06-16, Orin Nano Super 8GB, JetPack
6.2.2 / CUDA 12.6, Ollama 0.30.8 with the JetPack CUDA runner).

**Chosen model: `gemma4:e2b`** (Q4_K_M, native function-calling). The "E2B"
Per-Layer-Embeddings design keeps ~2B params active, so the on-disk 7.2 GB does
*not* translate to RAM:

| Metric | Measured |
|---|---|
| Resident (loaded, `ollama ps`) | **1.6 GB, 100% GPU**, ctx 4096 |
| Generation throughput | **~15 tok/s** (ctx 4096, GPU) |
| Tool-call round trip | **~5.4s** ("turn the lights down low" → `control_lights` → dimmed to 20%) |
| Free RAM with full display stack + kiosk + LLM resident | **~2.8 GB available** |

The 1.6 GB footprint plus ~2.8 GB headroom leaves comfortable room for
faster-whisper (CPU int8) + Piper alongside the LLM on the 8 GB **unified**
memory. Tool-calling gate (`VANAGENT_OLLAMA=1 pytest test_agent_ollama.py`)
green on-device: 2 passed — command→tool-call→FakeLight and general-question→no
tool-call.

**Keep context modest** (4096–8192, not the 131k max) — the KV cache scales with
it and the Orin's RAM is shared CPU+iGPU. The model name lives in
`VANAGENT_MODEL`, so swapping to a smaller fallback is a one-line change if
ASR/TTS co-residence turns out tight.

## Voice pipeline on real audio (U8c)

Verified end-to-end on the Orin through an **Anker PowerConf S330** (USB):
spoken **"hey jarvis… turn the lights down low"** → wake word fires → Whisper
transcribes → gemma calls `control_lights` → FakeLight dims to 20% → Piper
speaks the confirmation, all on-device with no cloud. A general question
("what is a leisure battery?") is answered offline with no tool call (AE3).

- **Wake word** (`hey_jarvis`, openWakeWord) triggered reliably in the van's
  acoustics — wake-word, not just push-to-talk, is viable as the filmed default.
  The pre-trained weights ship separately from the wheel; run
  `openwakeword.utils.download_models()` once on the device.
- **Co-resident memory** with everything hot (display stack + kiosk + LLM +
  wake/ASR/TTS):

  | Resident | Memory |
  |---|---|
  | `gemma4:e2b` (Ollama, GPU) | 1.6 GB |
  | Voice process (openWakeWord + faster-whisper + Piper + runtime) | ~610 MB RSS |
  | **Whole stack — `free` available** | **~2.2 GB**, swap ~0 |

  Comfortably above the ~1 GB floor, so the 8 GB unified budget holds with the
  full voice stack alongside the LLM.
- **System prompt matters for a 2B model.** With the lights-first prompt,
  gemma4:e2b deflected general questions back to the lights; reordering so tool
  use is explicitly scoped to actual light requests fixed AE3 without regressing
  tool-calling. See `agent.py`.
- **VAD endpointing tuned from calibration.** It first over-captured (15–25 s
  windows) in the van. Measuring per-frame RMS through the S330
  (`scripts/vad_calibrate.py`) showed a clean gap — noise floor maxes ~210,
  speech frames run 1400+ — so the threshold went to **500** and the silence
  tail from 30 to **14 frames (~1.1 s)**. Verified live: the captured utterance
  is now a tight 2.4 s window and the spoken reply follows about a second after
  you stop talking. Both knobs are env-overridable (`VANAGENT_VAD`,
  `VANAGENT_SILENCE`) for re-tuning in louder ambient.
- **Response latency is dominated by the LLM, not the VAD.** Per-stage timing
  on a warm model: ASR ~1.7s, agent ~5.4s (originally two round-trips for a tool
  call — decide the tool, then phrase the reply), TTS ~0.4s. The cold first load
  added several more seconds, so the Ollama client now sets `keep_alive`
  (`VANAGENT_KEEP_ALIVE`, default 30m) to keep gemma resident between turns. The
  second round-trip is now removed for tool calls (see below).
- **Feedback earcons** (`earcons.py`): a rising two-note on wake ("listening")
  and a lower note when a command is recognised ("thinking"). They stand in for
  an on-screen prompt and mask the few seconds of LLM latency; a tone won't
  re-trigger the wake word the way the spoken reply can.
- **Templated tool replies (~−2.5s) — shipped (U1/KTD1).** The agent no longer
  makes a second LLM call to re-phrase a tool result. Tool handlers return a
  speakable confirmation ("Lights dimmed to 20%.") and the agent speaks it
  directly, capping a tool command at one LLM round-trip. General (no-tool)
  questions are unaffected. This is tier 1 of a larger idea — a self-solidifying
  **procedural memory** cache that learns repeated commands and serves them with
  zero LLM round-trips (U2–U4). See
  `docs/brainstorms/2026-06-20-procedural-memory-fast-path-idea.md` and
  `docs/plans/2026-06-28-001-feat-voice-fast-path-and-lookup-plan.md`.
- **Half-duplex gating (echo self-trigger fix).** Playback blocks the loop, so
  the mic queues seconds of frames full of our own audio echoing back; the
  moment playback ends that backlog floods in and re-fires the wake word /
  becomes a phantom 15–20 s "utterance". After each playback the pipeline (a)
  deafens for a beat (0.2 s after the wake chirp, 0.6 s after replies) so the
  echo burst is dropped before real-time listening resumes, and (b) calls
  `wake.reset()` to clear openWakeWord's rolling prediction + feature buffers,
  so the reply's tail can't bridge into a false wake once listening resumes —
  the latter was the cause of replies beeping themselves awake even after the
  time guard. Wake confidence is tunable live (`VANAGENT_WAKE_THRESHOLD`,
  default 0.5). Gated on an injectable clock for tests.
