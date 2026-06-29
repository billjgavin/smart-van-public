"""Procedural fast-path: canonicalizer (U2), then the episodic store +
cache state machine (U3) and its agent integration (U4).

The canonicalizer collapses equivalent phrasings of a tool-backed command to
one deterministic key, masking the dim level to <NUM> while keeping the light
target in the key so distinct targets stay distinct (KTD2). A non-command, an
unparseable level, or an out-of-range level returns the miss sentinel so the
caller falls through to the LLM.
"""

import pytest

from vanagent.procedural import LIVE, OBSERVING, SHADOW, ProceduralStore, canonicalize

SINGLE = ["spots"]
MULTI = ["spots", "bed"]


# --- AE2: synonym + word-order equivalence ---------------------------------

def test_on_synonyms_and_word_order_share_one_key():
    keys = {
        canonicalize("turn the lights on", MULTI).key,
        canonicalize("switch on the lights", MULTI).key,
        canonicalize("lights on", MULTI).key,
    }
    assert len(keys) == 1


def test_off_command_keys_distinctly_from_on():
    assert canonicalize("lights off", MULTI).key != canonicalize("lights on", MULTI).key


# --- slot masking: <NUM> shares a key, slot value is extracted -------------

def test_dim_masks_level_to_one_key_but_extracts_the_value():
    a = canonicalize("dim the lights to 30", MULTI)
    b = canonicalize("dim lights to thirty", MULTI)
    assert a.key == b.key  # level masked to <NUM> in the key
    assert a.level == 30 and b.level == 30
    # a different level shares the same masked key (one procedure, many values)
    assert canonicalize("dim the lights to 40", MULTI).key == a.key


# --- number-word parsing 0-100, compounds, out-of-range miss ---------------

def test_number_words_including_compounds():
    assert canonicalize("dim the lights to thirty-five", MULTI).level == 35
    assert canonicalize("dim the lights to one hundred", MULTI).level == 100
    assert canonicalize("dim the lights to five", MULTI).level == 5


def test_out_of_range_level_is_a_miss():
    assert canonicalize("dim the lights to a hundred and ten", MULTI) is None
    assert canonicalize("dim the lights to two hundred", MULTI) is None


def test_dim_without_a_parseable_level_is_a_miss():
    # "down low" is vague — no number to key on, so let the LLM handle it.
    assert canonicalize("turn the lights down low", MULTI) is None


# --- light-name masking and target distinctness ----------------------------

def test_named_light_is_extracted_and_keys_distinctly_when_lights_differ():
    spots = canonicalize("turn on the spots", MULTI)
    allk = canonicalize("turn the lights on", MULTI)
    assert spots.light == "spots"
    assert spots.key != allk.key  # distinct targets, distinct keys


def test_generic_lights_equal_the_only_light_when_registry_has_one():
    # With a single light, "the lights" unambiguously means that light, so the
    # generic phrasing and the named phrasing resolve to the same key.
    assert canonicalize("turn the lights on", SINGLE).key == canonicalize("turn on the spots", SINGLE).key


# --- misses: never invent a tool key for non-commands ----------------------

def test_novel_phrasing_outside_the_action_map_is_a_miss():
    assert canonicalize("party mode", MULTI) is None


def test_non_command_text_is_a_miss():
    assert canonicalize("what is a leisure battery?", MULTI) is None
    assert canonicalize("what's the weather here?", MULTI) is None


# === U3: episodic store + procedural cache state machine ====================

@pytest.fixture
def store(tmp_path):
    # Low thresholds + short decay window so the state machine is exercised
    # quickly and deterministically; production reads env-overridable defaults.
    return ProceduralStore(
        path=str(tmp_path / "procedural.db"),
        promote_n=3,
        shadow_n=3,
        decay_window_s=100.0,
    )


def _to_live(store, command, now=0.0):
    """Drive a key all the way to LIVE: PROMOTE_N successes -> SHADOW, then
    SHADOW_AGREE_N agreements -> LIVE."""
    for _ in range(store.promote_n):
        store.record_resolved(command, now=now)
    for _ in range(store.shadow_n):
        store.record_shadow(command.key, agreed=True, now=now)
    return command.key


def test_promote_to_shadow_after_promote_n_successes(store):
    cmd = canonicalize("turn the lights on", MULTI)
    for i in range(store.promote_n - 1):
        store.record_resolved(cmd)
        assert store.state_of(cmd.key) == OBSERVING  # not yet
    store.record_resolved(cmd)
    assert store.state_of(cmd.key) == SHADOW  # AE1 (store half): SHADOW, not LIVE


def test_shadow_agreements_promote_to_live(store):
    cmd = canonicalize("turn the lights on", MULTI)
    for _ in range(store.promote_n):
        store.record_resolved(cmd)
    for i in range(store.shadow_n - 1):
        store.record_shadow(cmd.key, agreed=True)
        assert store.state_of(cmd.key) == SHADOW
    store.record_shadow(cmd.key, agreed=True)
    assert store.state_of(cmd.key) == LIVE


def test_shadow_disagreement_resets_the_agreement_counter(store):
    cmd = canonicalize("turn the lights on", MULTI)
    for _ in range(store.promote_n):
        store.record_resolved(cmd)
    store.record_shadow(cmd.key, agreed=True)
    store.record_shadow(cmd.key, agreed=False)  # reset
    store.record_shadow(cmd.key, agreed=True)
    store.record_shadow(cmd.key, agreed=True)
    assert store.state_of(cmd.key) == SHADOW  # only 2 consecutive, needs 3
    store.record_shadow(cmd.key, agreed=True)
    assert store.state_of(cmd.key) == LIVE


def test_live_procedure_reinforces_strength_on_each_hit(store):
    cmd = canonicalize("turn the lights on", MULTI)
    _to_live(store, cmd)
    before = store.get(cmd.key).strength
    store.record_hit(cmd.key)
    store.record_hit(cmd.key)
    assert store.get(cmd.key).strength > before


def test_device_error_hard_demotes_a_live_procedure(store):
    # AE3 (store half): an error wipes live status back to OBSERVING.
    cmd = canonicalize("turn the lights on", MULTI)
    _to_live(store, cmd)
    assert store.state_of(cmd.key) == LIVE
    store.record_failure(cmd.key)
    assert store.state_of(cmd.key) == OBSERVING


def test_result_mismatch_demotes_the_procedure(store):
    # A result that differs from the expected template is a failure too.
    cmd = canonicalize("dim the lights to 30", MULTI)
    _to_live(store, cmd)
    store.record_failure(cmd.key)
    assert store.state_of(cmd.key) == OBSERVING


def test_decay_drops_an_unused_procedure(store):
    cmd = canonicalize("turn the lights on", MULTI)
    store.record_resolved(cmd, now=0.0)
    assert store.state_of(cmd.key) == OBSERVING
    # Far in the future: many decay windows elapsed with no use -> removed.
    removed = store.decay(now=1_000_000.0)
    assert removed >= 1
    assert store.state_of(cmd.key) is None


def test_state_survives_reopen_at_the_same_path(tmp_path):
    path = str(tmp_path / "procedural.db")
    cmd = canonicalize("turn the lights on", MULTI)
    s1 = ProceduralStore(path=path, promote_n=3, shadow_n=3)
    for _ in range(3):
        s1.record_resolved(cmd)
    assert s1.state_of(cmd.key) == SHADOW
    s1.close()
    s2 = ProceduralStore(path=path, promote_n=3, shadow_n=3)
    assert s2.state_of(cmd.key) == SHADOW  # reflash-survival analogue
