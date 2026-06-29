"""The agent loop: user text in, assistant text out, tools in between."""

from vanagent.llm import LLMClient
from vanagent.procedural import (
    LIVE,
    OBSERVING,
    SHADOW,
    Command,
    ProceduralStore,
    canonicalize,
)
from vanagent.tools import ToolBox

SYSTEM_PROMPT = (
    "You are the van assistant. You can control the van lights and look things "
    "up using the provided tools, and you answer any other question helpfully "
    "from your own general knowledge. Replies are spoken aloud, so answer in a "
    "single short sentence, plain and natural, with no markup or lists. Only use "
    "a tool when the user actually wants an action or a lookup; otherwise just "
    "talk."
)

MAX_HISTORY = 40  # turns kept besides the system prompt; bounds memory on the Orin


class Agent:
    def __init__(
        self,
        llm: LLMClient,
        registry,
        system_prompt: str = SYSTEM_PROMPT,
        procedural: ProceduralStore | None = None,
        lookups=None,
    ):
        self.llm = llm
        self.tools = ToolBox(registry, lookups=lookups)
        # In-memory by default so dev runs and tests never write to disk; the
        # Orin wiring (voice/__main__) injects a persistent store at the
        # gitignored data path so learned procedures survive restarts (KTD4).
        self.procedural = procedural or ProceduralStore(path=":memory:")
        self._messages: list[dict] = [{"role": "system", "content": system_prompt}]

    def _trim_history(self) -> None:
        if len(self._messages) > MAX_HISTORY + 1:
            self._messages = [self._messages[0], *self._messages[-MAX_HISTORY:]]

    def respond(self, user_text: str) -> str:
        self._trim_history()
        self._messages.append({"role": "user", "content": user_text})

        cmd = canonicalize(user_text, self.tools.light_names())
        state = self.procedural.state_of(cmd.key) if cmd else None

        # LIVE fast path (F2/AE1): a trusted, deterministic tool intent with
        # schema-valid slots fires the tool directly and speaks U1's templated
        # confirmation — zero LLM calls. A device error here hard-demotes the
        # procedure (R4/AE3) and falls through to the LLM for this same turn.
        if cmd is not None and state == LIVE and self._slots_valid(cmd):
            ok, text = self.tools.invoke("control_lights", cmd.tool_arguments())
            if ok:
                self.procedural.record_hit(cmd.key)
                self._messages.append({"role": "assistant", "content": text})
                return text
            self.procedural.record_failure(cmd.key)

        reply_text, llm_action = self._run_llm_turn()

        # Learn from what the LLM actually did. In SHADOW we only log whether the
        # procedure would have agreed (R5/AE4) — never serve from it. In
        # OBSERVING/miss we advance the key only when the LLM resolved it to the
        # same tool action, so a key promotes only on consistent behaviour.
        if cmd is not None:
            if state == SHADOW:
                self.procedural.record_shadow(cmd.key, agreed=(llm_action == cmd.action))
            elif state in (None, OBSERVING) and llm_action == cmd.action:
                self.procedural.record_resolved(cmd)
        return reply_text

    def _run_llm_turn(self) -> tuple[str, str | None]:
        """One LLM round-trip (U1). Returns the spoken reply and the action of
        the first control_lights call the model made, or None if it answered
        conversationally. Tool results are spoken via templated confirmations —
        no second round-trip to phrase them."""
        reply = self.llm.chat(self._messages, self.tools.definitions())
        if not reply.tool_calls:
            content = reply.content or ""
            self._messages.append({"role": "assistant", "content": content})
            return content, None
        self._messages.append(
            {
                "role": "assistant",
                "content": reply.content or "",
                "tool_calls": [
                    {"function": {"name": c.name, "arguments": c.arguments}}
                    for c in reply.tool_calls
                ],
            }
        )
        spoken = []
        llm_action: str | None = None
        for call in reply.tool_calls:
            result = self.tools.call(call.name, call.arguments)
            self._messages.append({"role": "tool", "content": result})
            spoken.append(result)
            if llm_action is None and call.name == "control_lights":
                llm_action = call.arguments.get("action")
        reply_text = " ".join(spoken)
        self._messages.append({"role": "assistant", "content": reply_text})
        return reply_text, llm_action

    def _slots_valid(self, cmd: Command) -> bool:
        """Validate a fast-path command against the control_lights schema before
        firing (R6): a wrong slot must fall through to the LLM, never short the
        device. The canonicalizer already enforces this; the guard is defence in
        depth against canonicalizer/schema drift."""
        if cmd.action not in ("on", "off", "dim"):
            return False
        if cmd.action == "dim" and not (isinstance(cmd.level, int) and 0 <= cmd.level <= 100):
            return False
        if cmd.light is not None and cmd.light not in self.tools.light_names():
            return False
        return True
