"""Agent loop against a scripted stub LLM — deterministic, no Ollama.

Covers AE2 and AE3 at the text level: lights commands drive the device
layer through tool calls; general questions answer without tools.
"""

import pytest

from vancore.devices import Registry

from vanagent.agent import Agent
from vanagent.llm import Reply, ToolCall


class StubLLM:
    """Returns scripted replies in order; records what it was asked."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def chat(self, messages, tools):
        self.requests.append({"messages": list(messages), "tools": tools})
        return self.replies.pop(0)


@pytest.fixture
def registry():
    return Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})


def make_agent(registry, replies):
    return Agent(llm=StubLLM(replies), registry=registry)


def test_lights_command_executes_tool_in_one_llm_call(registry):
    # AE5: a tool command costs exactly one LLM round-trip — the spoken reply
    # is the tool's own templated confirmation, not a second model call.
    agent = make_agent(
        registry,
        [Reply(tool_calls=[ToolCall("control_lights", {"action": "dim", "level": 20})])],
    )
    answer = agent.respond("dim the lights to 20")
    assert registry.get("spots").state() == registry.get("spots").state().__class__(on=True, level=0.2)
    assert "20" in answer
    assert len(agent.llm.requests) == 1  # was two before the fast path


def test_general_question_answers_without_touching_devices(registry):
    agent = make_agent(registry, [Reply(content="Edinburgh is the capital of Scotland.")])
    answer = agent.respond("what is the capital of Scotland?")
    assert "Edinburgh" in answer
    assert registry.get("spots").state().on is False


def test_tool_confirmation_is_spoken_directly_without_second_round_trip(registry):
    # The fast path speaks the tool's templated confirmation and never loops
    # back to the LLM to phrase the result (AE5).
    agent = Agent(
        llm=StubLLM([Reply(tool_calls=[ToolCall("control_lights", {"action": "on"})])]),
        registry=registry,
    )
    answer = agent.respond("lights on")
    assert registry.get("spots").state().on is True
    assert "on" in answer.lower()
    assert len(agent.llm.requests) == 1


def test_device_failure_surfaces_as_graceful_answer_not_crash(registry):
    class Broken:
        name = "spots"

        def __getattr__(self, _):
            from vancore.devices import DeviceUnavailable

            def fail(*a, **k):
                raise DeviceUnavailable("spots: unreachable")

            return fail

    broken_registry = Registry({"spots": Broken()})
    agent = Agent(
        llm=StubLLM(
            [Reply(tool_calls=[ToolCall("control_lights", {"action": "on", "light": "spots"})])]
        ),
        registry=broken_registry,
    )
    answer = agent.respond("lights on")
    # The device error comes back as a spoken, non-crashing reply built from
    # the tool's error string — still one LLM call, no re-phrasing round-trip.
    assert "unreachable" in answer.lower() or "sorry" in answer.lower()
    assert len(agent.llm.requests) == 1


def test_general_knowledge_question_offers_tools_but_invokes_none(registry):
    # AE8: a van-life question ("what is a leisure battery?") is answered
    # conversationally; tools are offered to the model but none is invoked.
    agent = make_agent(
        registry,
        [Reply(content="A leisure battery powers your van's appliances off-grid.")],
    )
    answer = agent.respond("what is a leisure battery?")
    assert "leisure battery" in answer.lower()
    assert agent.llm.requests[0]["tools"], "tools should still be offered to the model"
    assert registry.get("spots").state().on is False  # no tool fired


def test_conversation_history_carries_between_turns(registry):
    agent = make_agent(
        registry,
        [Reply(content="Hello Bill."), Reply(content="As I said, hello.")],
    )
    agent.respond("hi")
    agent.respond("what did you just say?")
    second_request = agent.llm.requests[1]
    contents = [m.get("content") for m in second_request["messages"]]
    assert "Hello Bill." in contents


def test_history_is_bounded_for_long_sessions(registry):
    replies = [Reply(content=f"reply {i}") for i in range(60)]
    agent = make_agent(registry, replies)
    for i in range(60):
        agent.respond(f"message {i}")
    last_request = agent.llm.requests[-1]["messages"]
    assert len(last_request) <= 42
    assert last_request[0]["role"] == "system"  # system prompt always kept


# === U4: procedural fast path integrated into Agent.respond() ===============

from vanagent.procedural import LIVE, OBSERVING, SHADOW, ProceduralStore, canonicalize
import vanagent.agent as agent_module


def _store(tmp_path, **kw):
    kw.setdefault("promote_n", 2)
    kw.setdefault("shadow_n", 2)
    return ProceduralStore(path=str(tmp_path / "p.db"), **kw)


def _on():
    return Reply(tool_calls=[ToolCall("control_lights", {"action": "on"})])


def _drive_to_live(agent, store, phrase, registry, n):
    """Say a learnable command enough times (LLM resolving it the same way each
    turn) to walk it OBSERVING -> SHADOW -> LIVE."""
    for _ in range(n):
        agent.respond(phrase)
    key = canonicalize(phrase, registry.light_names()).key
    return key


def test_repeated_command_becomes_a_zero_llm_fast_path(registry, tmp_path):
    # AE1: after enough consistent turns the command serves with no LLM call.
    store = _store(tmp_path)  # promote_n=2, shadow_n=2 -> LIVE after 4 LLM turns
    agent = Agent(llm=StubLLM([_on() for _ in range(4)]), registry=registry, procedural=store)
    key = _drive_to_live(agent, store, "turn the lights on", registry, 4)
    assert store.state_of(key) == LIVE

    before = len(agent.llm.requests)
    answer = agent.respond("turn the lights on")  # the hit
    assert len(agent.llm.requests) == before  # zero LLM calls
    assert registry.get("spots").state().on is True
    assert "on" in answer.lower()


def test_canonical_equivalence_serves_synonyms_from_one_procedure(registry, tmp_path):
    # AE2: once LIVE, every synonym of the command serves from the same procedure.
    store = _store(tmp_path)
    agent = Agent(llm=StubLLM([_on() for _ in range(4)]), registry=registry, procedural=store)
    _drive_to_live(agent, store, "turn the lights on", registry, 4)

    before = len(agent.llm.requests)
    agent.respond("switch on the lights")
    agent.respond("lights on")
    assert len(agent.llm.requests) == before  # both served, no LLM
    assert registry.get("spots").state().on is True


def test_no_live_serve_until_shadow_agreements_complete(registry, tmp_path):
    # AE4: reaching PROMOTE_N gets to SHADOW, not LIVE; the LLM is still called
    # through the whole shadow window.
    store = _store(tmp_path, promote_n=2, shadow_n=2)
    agent = Agent(llm=StubLLM([_on() for _ in range(6)]), registry=registry, procedural=store)
    key = canonicalize("turn the lights on", registry.light_names()).key

    agent.respond("turn the lights on")
    agent.respond("turn the lights on")
    assert store.state_of(key) == SHADOW  # PROMOTE_N reached, not yet live

    n_before_shadow = len(agent.llm.requests)
    agent.respond("turn the lights on")  # shadow turn: LLM still called
    assert len(agent.llm.requests) == n_before_shadow + 1
    agent.respond("turn the lights on")  # second agreement -> LIVE
    assert store.state_of(key) == LIVE


def test_shadow_disagreement_keeps_it_in_shadow(registry, tmp_path):
    store = _store(tmp_path, promote_n=2, shadow_n=2)
    # 2 promote turns + 1 disagreeing (conversational) turn + 2 agreements
    replies = [_on(), _on(), Reply(content="The lights are already on."), _on(), _on()]
    agent = Agent(llm=StubLLM(replies), registry=registry, procedural=store)
    key = canonicalize("turn the lights on", registry.light_names()).key

    agent.respond("turn the lights on")
    agent.respond("turn the lights on")  # SHADOW
    agent.respond("turn the lights on")  # LLM declined the tool -> disagreement, reset
    assert store.state_of(key) == SHADOW
    agent.respond("turn the lights on")  # agree 1
    assert store.state_of(key) == SHADOW
    agent.respond("turn the lights on")  # agree 2 -> LIVE
    assert store.state_of(key) == LIVE


def test_conversational_utterance_never_short_circuits(registry, tmp_path):
    # R6: a general question is a canonicalizer miss, so it always reaches the LLM.
    store = _store(tmp_path)
    agent = Agent(
        llm=StubLLM([Reply(content="A leisure battery runs your appliances off-grid.")]),
        registry=registry,
        procedural=store,
    )
    answer = agent.respond("what is a leisure battery?")
    assert len(agent.llm.requests) == 1
    assert "leisure battery" in answer.lower()


def test_live_key_with_invalid_slot_falls_through_to_llm(registry, tmp_path, monkeypatch):
    # R6: even a LIVE key must not fire the tool with an out-of-schema slot.
    store = _store(tmp_path)
    dim = lambda: Reply(tool_calls=[ToolCall("control_lights", {"action": "dim", "level": 30})])
    agent = Agent(llm=StubLLM([dim() for _ in range(5)]), registry=registry, procedural=store)
    _drive_to_live(agent, store, "dim the lights to 30", registry, 4)
    key = canonicalize("dim the lights to 30", registry.light_names()).key
    assert store.state_of(key) == LIVE

    # Simulate canonicalizer/schema drift: same LIVE key, but an invalid level.
    bad = canonicalize("dim the lights to 30", registry.light_names())
    bad = bad.__class__(key=bad.key, action="dim", light=None, level=150)
    monkeypatch.setattr(agent_module, "canonicalize", lambda text, names: bad)
    before = len(agent.llm.requests)
    agent.respond("dim the lights to 30")
    assert len(agent.llm.requests) == before + 1  # fell through to the LLM


def test_device_error_on_fast_path_demotes_and_reinvokes_llm(tmp_path):
    # AE3 (integration): a LIVE hit that errors hard-demotes the procedure and
    # re-runs the LLM for the same turn.
    from vancore.devices import DeviceUnavailable, FakeLight, Registry

    class BrokenLight(FakeLight):
        def switch_on(self):
            raise DeviceUnavailable(f"{self.name}: unreachable")

    registry = Registry({"spots": BrokenLight("spots")})
    store = _store(tmp_path, promote_n=2, shadow_n=1)  # 3 turns to LIVE, +1 fallthrough
    agent = Agent(llm=StubLLM([_on() for _ in range(4)]), registry=registry, procedural=store)
    key = canonicalize("turn the lights on", registry.light_names()).key
    for _ in range(3):
        agent.respond("turn the lights on")
    assert store.state_of(key) == LIVE

    before = len(agent.llm.requests)
    answer = agent.respond("turn the lights on")  # fast path fails
    assert len(agent.llm.requests) == before + 1  # re-invoked the LLM this turn
    assert store.state_of(key) == OBSERVING  # hard-demoted
    assert "unreachable" in answer.lower() or "sorry" in answer.lower()
