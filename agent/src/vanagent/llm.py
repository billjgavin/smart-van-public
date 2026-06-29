"""LLM client seam: the agent depends on this protocol, not on Ollama.

Tests script a stub; production uses OllamaClient against a local model.
"""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict


@dataclass(frozen=True)
class Reply:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMClient(Protocol):
    def chat(self, messages: list[dict], tools: list[dict]) -> Reply: ...


class OllamaClient:
    """Local model via Ollama's chat API (all inference on-device, R8)."""

    def __init__(self, model: str, host: str | None = None, keep_alive: str | None = None):
        import ollama
        import os

        self.model = model
        # Keep the model resident between turns so each command skips the cold
        # load (~seconds of disk read + CUDA init). Idle weights cost negligible
        # power and no wear; the only cost is holding ~1.6GB, which the budget
        # has. Default 30m keeps it warm across a session and frees it overnight;
        # set VANAGENT_KEEP_ALIVE=-1 to pin it forever. (U8c latency work.)
        self.keep_alive = keep_alive or os.environ.get("VANAGENT_KEEP_ALIVE", "30m")
        self._client = ollama.Client(host=host)

    def chat(self, messages: list[dict], tools: list[dict]) -> Reply:
        # think=False disables qwen3's reasoning mode. With it on, a single turn
        # took ~220s on CPU and often returned no tool call at all; off, it's ~7x
        # faster and answers directly — essential for a voice assistant. Models
        # without a thinking mode accept the flag harmlessly.
        response = self._client.chat(
            model=self.model, messages=messages, tools=tools, think=False,
            keep_alive=self.keep_alive,
        )
        message = response["message"]
        calls = [
            ToolCall(c["function"]["name"], dict(c["function"]["arguments"]))
            for c in message.get("tool_calls") or []
        ]
        return Reply(content=message.get("content") or None, tool_calls=calls)
