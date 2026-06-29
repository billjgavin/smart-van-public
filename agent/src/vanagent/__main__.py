"""Terminal chat with the agent (text mode, no voice).

    python -m vanagent [config.yaml]

Requires a local Ollama server. Model from VANAGENT_MODEL (default gemma4:e2b).
Without a config file, a single FakeLight named "spots" is used.
"""

import os
import sys

from vancore.devices import Registry

from vanagent.agent import Agent
from vanagent.llm import OllamaClient


def main() -> None:
    if len(sys.argv) > 1:
        registry = Registry.from_file(sys.argv[1])
    else:
        registry = Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})
    model = os.environ.get("VANAGENT_MODEL", "gemma4:e2b")
    agent = Agent(llm=OllamaClient(model), registry=registry)
    print(f"vanagent ({model}) — ctrl-d to exit")
    while True:
        try:
            text = input("you> ").strip()
        except EOFError:
            print()
            return
        if not text:
            continue
        print(f"van> {agent.respond(text)}")
        for light in registry.lights():
            print(f"     [{light.name}: {light.state()}]")


if __name__ == "__main__":
    main()
