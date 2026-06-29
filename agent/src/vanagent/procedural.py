"""Procedural fast path: turn a spoken command into a deterministic key.

The canonicalizer (U2) is the keying layer beneath the self-solidifying
procedural cache (U3/U4). It collapses equivalent phrasings of a tool-backed
command to one key so that "turn the lights on", "switch on the lights", and
"lights on" all land on the same procedure. It is intentionally narrow: it only
recognises the closed action set of the `control_lights` tool (on / off / dim).
Anything it is not certain about — a general question, a vague command, an
out-of-range level — returns the miss sentinel ``None`` so the caller falls
through to the LLM. A wrong key is far worse than a miss (KTD2), so the bias is
always to miss.

Keying rules (KTD2):
- the dim *level* is masked to ``<NUM>`` in the key, so "dim to 30" and "dim to
  40" share one procedure; the raw value is kept in ``level`` for execution.
- the light *target* stays in the key, so controlling "the spots" keys
  distinctly from "all the lights" whenever the registry has more than one
  light. With a single light the generic phrasing resolves to that light.
"""

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

_LIGHT_WORDS = {"light", "lights", "lamp", "lamps"}

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}
_NUMWORDS = _UNITS | _TENS

# Action synonyms. "dim" is detected separately (it can come with a level word
# like "set"/"brightness" and must win over a stray "on"/"off").
_OFF_WORDS = {"off"}
_ON_WORDS = {"on"}
_DIM_WORDS = {"dim", "dimmed", "lower", "brightness", "set", "percent"}


@dataclass(frozen=True)
class Command:
    """A canonicalised, tool-backed command. ``key`` is the cache key; the
    remaining fields reconstruct the tool call on a hit."""

    key: str
    action: str            # on | off | dim
    light: str | None      # concrete light name, or None for "all"
    level: int | None      # dim percentage 0-100, else None

    def tool_arguments(self) -> dict:
        """Arguments for ``ToolBox.call('control_lights', ...)``."""
        args: dict = {"action": self.action}
        if self.level is not None:
            args["level"] = self.level
        if self.light is not None:
            args["light"] = self.light
        return args


def _tokens(text: str) -> list[str]:
    cleaned = "".join(c.lower() if (c.isalnum() or c.isspace()) else " " for c in text)
    # split number-word hyphens too ("thirty-five" -> "thirty five"); the
    # replacement above already turned "-" into a space.
    return [t for t in cleaned.split() if t]


def _words_to_number(words: list[str]) -> int | None:
    total = 0
    seen = False
    for w in words:
        if w in _NUMWORDS:
            total += _NUMWORDS[w]
            seen = True
        elif w == "hundred":
            total = (total or 1) * 100
            seen = True
        elif w == "and":
            continue
        else:
            return None
    return total if seen else None


def _extract_level(tokens: list[str]) -> int | None:
    """Pull a numeric level from the tokens: a bare digit, or a contiguous run
    of number-words. Returns None when there is no number to key on."""
    for t in tokens:
        if t.isdigit():
            return int(t)
    run: list[str] = []
    for t in tokens:
        if t in _NUMWORDS or t == "hundred" or (t == "and" and run):
            run.append(t)
        elif run:
            break
    return _words_to_number(run) if run else None


def _detect_action(tokens: list[str]) -> str | None:
    token_set = set(tokens)
    has_number = any(t.isdigit() or t in _NUMWORDS for t in tokens)
    if token_set & _DIM_WORDS or (has_number and "to" in token_set):
        return "dim"
    if token_set & _OFF_WORDS:
        return "off"
    if token_set & _ON_WORDS:
        return "on"
    return None


def _resolve_target(named: str | None, light_names: list[str]) -> str:
    if named is not None:
        return named
    # Generic "lights": unambiguous only when there is exactly one light.
    if len(light_names) == 1:
        return light_names[0]
    return "all"


def canonicalize(text: str, light_names: list[str]) -> Command | None:
    """Canonicalise ``text`` into a :class:`Command`, or return ``None`` (miss).

    ``light_names`` is the registry's known light names, used to recognise a
    specific target and to resolve generic "lights" on a single-light van.
    """
    known = {n.lower() for n in light_names}
    tokens = _tokens(text)

    named = next((t for t in tokens if t in known), None)
    mentions_light = named is not None or any(t in _LIGHT_WORDS for t in tokens)
    if not mentions_light:
        return None

    action = _detect_action(tokens)
    if action is None:
        return None

    level: int | None = None
    if action == "dim":
        level = _extract_level(tokens)
        if level is None or not 0 <= level <= 100:
            return None  # vague or out-of-range — fall through to the LLM

    target = _resolve_target(named, [n.lower() for n in light_names])
    masked_level = "<NUM>" if action == "dim" else "-"
    key = f"control_lights|{action}|{masked_level}|{target}"
    return Command(key=key, action=action, light=named, level=level)


# === Procedural cache: a per-key state machine over a SQLite store (U3) ======
#
# A canonical key advances OBSERVING -> SHADOW -> LIVE as the same command is
# resolved by the LLM, then watched in shadow, then trusted (KTD3). Strength
# reinforces on use and decays on disuse; any device error or result mismatch
# hard-demotes the key back to OBSERVING so a wrong procedure can never persist.
# The store mirrors SqliteHistoryStore's thread-safe Lock + path convention and
# lives under the gitignored on-device data dir, surviving Orin reflashes (KTD4).

OBSERVING = "OBSERVING"
SHADOW = "SHADOW"
LIVE = "LIVE"

_DEFAULT_PROMOTE_N = 3
_DEFAULT_SHADOW_N = 3
_DEFAULT_DECAY_WINDOW_S = 30 * 24 * 60 * 60  # disuse for ~a month decays a point


def default_db_path() -> str:
    """On-device data dir, gitignored and outside the OS partition so it
    survives a reflash (KTD4). Mirrors the van.yaml / Victron-dump convention."""
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return str(base / "vanagent" / "procedural.db")


@dataclass
class Procedure:
    key: str
    action: str
    target: str
    state: str
    successes: int
    agreements: int
    strength: float
    last_used: float


class ProceduralStore:
    """Episodic log + procedures table behind one SQLite file. Thread-safe:
    the voice loop writes from its turn thread while telemetry-style decay
    sweeps may run elsewhere."""

    def __init__(
        self,
        path: str | None = None,
        promote_n: int | None = None,
        shadow_n: int | None = None,
        decay_window_s: float | None = None,
    ):
        self.promote_n = promote_n or int(os.environ.get("VANAGENT_PROMOTE_N", _DEFAULT_PROMOTE_N))
        self.shadow_n = shadow_n or int(os.environ.get("VANAGENT_SHADOW_N", _DEFAULT_SHADOW_N))
        self.decay_window_s = decay_window_s or float(
            os.environ.get("VANAGENT_DECAY", _DEFAULT_DECAY_WINDOW_S)
        )
        path = path or default_db_path()
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS procedures ("
            "key TEXT PRIMARY KEY, action TEXT NOT NULL, target TEXT NOT NULL, "
            "state TEXT NOT NULL, successes INTEGER NOT NULL, "
            "agreements INTEGER NOT NULL, strength REAL NOT NULL, "
            "last_used REAL NOT NULL)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS episodic ("
            "key TEXT NOT NULL, ts REAL NOT NULL, action TEXT NOT NULL, "
            "target TEXT NOT NULL, level INTEGER)"
        )
        self._conn.commit()

    # --- reads ---------------------------------------------------------------

    def get(self, key: str) -> Procedure | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM procedures WHERE key = ?", (key,)
            ).fetchone()
        return self._to_procedure(row) if row else None

    def state_of(self, key: str) -> str | None:
        proc = self.get(key)
        return proc.state if proc else None

    # --- writes / transitions ------------------------------------------------

    def record_resolved(self, command: Command, now: float | None = None) -> None:
        """An LLM-resolved tool turn. Seeds a key at OBSERVING and advances it to
        SHADOW after ``promote_n`` consistent successes. A no-op beyond OBSERVING
        except to freshen last_used — SHADOW/LIVE are driven by their own paths."""
        now = self._now(now)
        target = command.light or "all"
        with self._lock:
            self._conn.execute(
                "INSERT INTO episodic (key, ts, action, target, level) VALUES (?, ?, ?, ?, ?)",
                (command.key, now, command.action, target, command.level),
            )
            row = self._conn.execute(
                "SELECT * FROM procedures WHERE key = ?", (command.key,)
            ).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO procedures VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (command.key, command.action, target, OBSERVING, 1, 0, 1.0, now),
                )
            elif row["state"] == OBSERVING:
                successes = row["successes"] + 1
                state = SHADOW if successes >= self.promote_n else OBSERVING
                self._conn.execute(
                    "UPDATE procedures SET successes = ?, agreements = 0, "
                    "strength = ?, state = ?, last_used = ? WHERE key = ?",
                    (successes, row["strength"] + 1, state, now, command.key),
                )
            else:
                self._conn.execute(
                    "UPDATE procedures SET last_used = ? WHERE key = ?", (now, command.key)
                )
            self._conn.commit()

    def record_shadow(self, key: str, agreed: bool, now: float | None = None) -> None:
        """One shadow turn: the procedure's action is compared to the LLM's.
        ``shadow_n`` *consecutive* agreements promote to LIVE; any disagreement
        resets the counter (R5/AE4). No-op unless the key is in SHADOW."""
        now = self._now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM procedures WHERE key = ?", (key,)
            ).fetchone()
            if row is None or row["state"] != SHADOW:
                return
            if not agreed:
                self._conn.execute(
                    "UPDATE procedures SET agreements = 0, last_used = ? WHERE key = ?",
                    (now, key),
                )
            else:
                agreements = row["agreements"] + 1
                if agreements >= self.shadow_n:
                    self._conn.execute(
                        "UPDATE procedures SET state = ?, agreements = ?, "
                        "strength = ?, last_used = ? WHERE key = ?",
                        (LIVE, agreements, row["strength"] + 1, now, key),
                    )
                else:
                    self._conn.execute(
                        "UPDATE procedures SET agreements = ?, last_used = ? WHERE key = ?",
                        (agreements, now, key),
                    )
            self._conn.commit()

    def record_hit(self, key: str, now: float | None = None) -> None:
        """A successful LIVE fast-path serve: reinforce strength."""
        now = self._now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT strength FROM procedures WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                return
            self._conn.execute(
                "UPDATE procedures SET strength = ?, last_used = ? WHERE key = ?",
                (row["strength"] + 1, now, key),
            )
            self._conn.commit()

    def record_failure(self, key: str, now: float | None = None) -> None:
        """A device error or result mismatch (R4/AE3): hard-demote to OBSERVING
        and zero the counters so the wrong procedure can never serve again until
        it re-earns trust from scratch."""
        now = self._now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT key FROM procedures WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                return
            self._conn.execute(
                "UPDATE procedures SET state = ?, successes = 0, agreements = 0, "
                "strength = 0, last_used = ? WHERE key = ?",
                (OBSERVING, now, key),
            )
            self._conn.commit()

    def decay(self, now: float | None = None) -> int:
        """Age every procedure by the number of decay windows elapsed since last
        use; remove any whose strength reaches zero. Returns the count removed."""
        now = self._now(now)
        removed = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, strength, last_used FROM procedures"
            ).fetchall()
            for row in rows:
                windows = int((now - row["last_used"]) // self.decay_window_s)
                if windows <= 0:
                    continue
                strength = row["strength"] - windows
                if strength <= 0:
                    self._conn.execute("DELETE FROM procedures WHERE key = ?", (row["key"],))
                    removed += 1
                else:
                    self._conn.execute(
                        "UPDATE procedures SET strength = ? WHERE key = ?", (strength, row["key"])
                    )
            self._conn.commit()
        return removed

    def close(self) -> None:
        self._conn.close()

    # --- helpers -------------------------------------------------------------

    @staticmethod
    def _now(now: float | None) -> float:
        return time.time() if now is None else now

    @staticmethod
    def _to_procedure(row: sqlite3.Row) -> Procedure:
        return Procedure(
            key=row["key"],
            action=row["action"],
            target=row["target"],
            state=row["state"],
            successes=row["successes"],
            agreements=row["agreements"],
            strength=row["strength"],
            last_used=row["last_used"],
        )
