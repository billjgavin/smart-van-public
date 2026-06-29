"""On-device smoke test against real Ollama (run on the Orin).

Skipped unless VANAGENT_OLLAMA=1. This is the sizing-spike harness: it
exercises real tool calling and prints rough latency for the record.
"""

import os
import time

import pytest

from vancore.devices import Registry

from vanagent.agent import Agent
from vanagent.llm import OllamaClient

pytestmark = pytest.mark.skipif(
    os.environ.get("VANAGENT_OLLAMA") != "1",
    reason="real-Ollama smoke test; set VANAGENT_OLLAMA=1 on the Orin",
)


@pytest.fixture
def registry():
    return Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})


def test_lights_command_round_trip(registry):
    agent = Agent(
        llm=OllamaClient(os.environ.get("VANAGENT_MODEL", "gemma4:e2b")), registry=registry
    )
    start = time.monotonic()
    answer = agent.respond("turn the lights down low")
    elapsed = time.monotonic() - start
    print(f"\nround trip: {elapsed:.1f}s — {answer!r}")
    state = registry.get("spots").state()
    assert state.on is True and state.level < 0.6


def test_general_question_round_trip(registry):
    agent = Agent(
        llm=OllamaClient(os.environ.get("VANAGENT_MODEL", "gemma4:e2b")), registry=registry
    )
    answer = agent.respond("in one short sentence, what is a leisure battery?")
    assert len(answer) > 0
    assert registry.get("spots").state().on is False
