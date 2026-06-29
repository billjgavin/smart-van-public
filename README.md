# smart-van

A bespoke edge-AI control system for a camper van, running entirely on a Jetson
Orin Nano. Local voice agent, live power telemetry, and a web dashboard, with no
cloud in the loop: speech recognition, the language model, and inference all run
on-device.

This is the portfolio snapshot of a private working repo. It is the code, minus
the operational notes and secrets that belong on the van.

## What it does

- **Voice control.** "Hey van, turn the lights down low" runs wake-word →
  speech-to-text → a quantized Gemma model (via Ollama) → tool call → device,
  then speaks the result back. No round-trip to a data centre.
- **Power telemetry.** Reads Victron BLE devices (SmartShunt, SmartSolar, Orion
  XS) by decoding their instant-readout advertisements, so battery, solar, and
  charge state are live without polling a cloud API.
- **Dashboard.** A FastAPI app serves a thin, server-rendered UI: battery,
  solar, lights, location, camera, 4G signal and data usage, and the voice
  transcript, laid out as draggable tiles.

## Architecture

Three installable packages, each with its own test seam:

- **`core/` (`vancore`)** — the device layer. A small capability contract (the
  `Light` protocol is the reference), Fake and Shelly drivers behind it, a
  device registry, a message-bus seam (`InMemoryBus` / `MqttBus`), and the
  Victron BLE telemetry parsers.
- **`agent/` (`vanagent`)** — the voice agent. An LLM seam (`chat(messages,
  tools) -> Reply`) with Ollama as the only production implementation, a tool
  layer that turns device failures into spoken strings rather than exceptions,
  and a wake-word → ASR → agent → TTS voice pipeline with thin hardware
  adapters.
- **`web/` (`vanweb`)** — a FastAPI app and the server-rendered dashboard,
  tested against an in-memory bus and canned router responses.

`deploy/` holds the systemd units, go2rtc camera config, and install templates
that run the stack on the Orin.

## Design for testing

The standing rule is that everything provable off-hardware is tested
off-hardware, test-first. The unit suite runs in well under a second with no
Ollama, no audio devices, and no van:

- the agent loop against a scripted stub LLM,
- tools against the device layer's `FakeLight`,
- the voice state machine against fixture WAVs,
- Victron parsing against captured golden dumps,
- web endpoints against an in-memory bus.

Hardware adapters stay thin, so nothing requires the van to test logic. The
small set of genuinely on-device checks (model latency, audio I/O, BLE) is
marked and run on the Orin.

## Stack

Jetson Orin Nano 8GB · Ollama (Gemma) · openWakeWord · faster-whisper · Piper ·
FastAPI · Victron BLE · Shelly · MQTT · Python.

## Status

A working, in-the-field system and an ongoing personal project. This public
snapshot tracks the private repo and is refreshed from it, never the other way
around.
