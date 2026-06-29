"""Tools the agent can call. Failures come back as strings for the model
to relay — a broken light should never crash the conversation."""

import unicodedata

import httpx

from vancore.devices import DeviceError, Registry


def _normalize_tool_name(name: str) -> str:
    """Small models (gemma4:e2b) sometimes emit a tool name with stray invisible
    characters — e.g. a trailing U+200B zero-width space — which break an exact
    match and surface as a spurious "unknown tool". Drop Unicode format
    characters and surrounding whitespace so the real tool still dispatches."""
    return "".join(c for c in name if unicodedata.category(c) != "Cf").strip()

_CONTROL_LIGHTS = {
    "type": "function",
    "function": {
        "name": "control_lights",
        "description": (
            "Switch or dim the van lights. Use action 'dim' with a level "
            "percentage for brightness; 'on'/'off' to switch. Omit 'light' "
            "to control all lights."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["on", "off", "dim"]},
                "level": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 100,
                    "description": "Brightness percent, only for 'dim'",
                },
                "light": {"type": "string", "description": "Light name, optional"},
            },
            "required": ["action"],
        },
    },
}


class ToolBox:
    def __init__(self, registry: Registry, lookups=None):
        self._registry = registry
        # Optional location-aware lookup tools (U5+). Injected so the agent
        # package never hard-depends on a GPS source — it's duck-typed.
        self._lookups = lookups

    def definitions(self) -> list[dict]:
        defs = [_CONTROL_LIGHTS]
        if self._lookups is not None:
            defs.extend(self._lookups.definitions())
        return defs

    def light_names(self) -> list[str]:
        """Known light names, for the procedural canonicalizer (U2/U4)."""
        return self._registry.light_names()

    def invoke(self, name: str, arguments: dict) -> tuple[bool, str]:
        """Run a tool, returning (ok, speakable_text). ``ok`` is False on any
        device or argument error so the procedural fast path (U4) can demote a
        misbehaving procedure; the text is always speakable either way."""
        name = _normalize_tool_name(name)
        if name == "control_lights":
            # Results are spoken aloud, so both the success and failure strings
            # read as plain English (U1/KTD1) — the agent returns them verbatim
            # with no second LLM round-trip to phrase them.
            try:
                return True, self._control_lights(**arguments)
            except DeviceError as exc:
                return False, f"Sorry, the lights didn't respond ({exc})."
            except (TypeError, ValueError) as exc:
                return False, f"Sorry, I couldn't make sense of that command ({exc})."
        if self._lookups is not None and self._lookups.handles(name):
            # Lookups self-handle their own HTTP/GPS failures and always return a
            # speakable string; an unexpected transport error becomes a clean
            # fallback rather than crashing the turn.
            try:
                return True, self._lookups.run(name, arguments)
            except httpx.HTTPError as exc:
                return False, f"Sorry, I couldn't complete that lookup ({exc})."
        return False, f"unknown tool: {name}"

    def call(self, name: str, arguments: dict) -> str:
        return self.invoke(name, arguments)[1]

    def _control_lights(self, action: str, level: int | None = None, light: str | None = None) -> str:
        targets = [self._registry.get(light)] if light else self._registry.lights()
        effective_level = level if level is not None else 50
        for target in targets:
            if action == "on":
                target.switch_on()
            elif action == "off":
                target.switch_off()
            elif action == "dim":
                target.set_level(effective_level / 100)
            else:
                return f"I don't know how to {action} the lights."
        label = light.capitalize() if light else "Lights"
        if action == "dim":
            return f"{label} dimmed to {effective_level}%."
        return f"{label} {action}."
