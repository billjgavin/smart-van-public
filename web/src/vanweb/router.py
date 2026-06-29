"""Router status, data counters, SMS, and controls from the Teltonika RUT955.

A sibling to ``RUT955Client`` (gps.py): same RutOS 6.06 reality — no JSON REST
API, so we drive ``gsmctl`` over SSH, one value per invocation. The difference
is that this client issues several distinct commands (status, counters, SMS,
controls), so the injected ``runner`` takes the command string to run rather
than being bound to a single fixed command. How to authenticate to the router
(key, legacy ssh-rsa, identity) lives in the Orin's ~/.ssh/config, not here.

Every read degrades to an unavailable/empty result rather than raising, so an
unreachable router shows a calm "no data" state on the dashboard (mirrors
``gps.location()``). The command formats were captured live on 2026-06-23.
"""

import logging
import subprocess

log = logging.getLogger(__name__)

# gsmctl prints one value per call; the order here MUST match the command.
# Captured live: -75 / -106 / 14.7 / -13.000000 / registered (home) /
# connected / LTE / vodafone UK / <iccid> / <imei>.
_STATUS_FIELDS = (
    "signal", "rsrp", "sinr", "rsrq",
    "net_state", "conn_state", "conn_type", "operator", "iccid", "imei",
)
_STATUS_CMD = (
    "gsmctl -q; gsmctl -W; gsmctl -Z; gsmctl -M; gsmctl -g; "
    "gsmctl -j; gsmctl -t; gsmctl -o; gsmctl -J; gsmctl -i"
)


def _decode(raw: bytes) -> str:
    """Decode router output as latin-1.

    RutOS gsmctl emits SMS text as latin-1, not UTF-8 — the GBP sign arrives as
    a lone 0xA3 byte. A UTF-8 decode raises on that and silently empties the
    inbox; latin-1 maps every byte and renders £ correctly. Status output is
    pure ASCII, a strict subset, so it is unaffected.
    """
    return raw.decode("latin-1")


def _ssh_runner(host: str, user: str):
    def run(cmd: str) -> str:
        argv = [
            "ssh",
            "-o", "BatchMode=yes",      # never prompt — this runs under systemd
            "-o", "ConnectTimeout=4",
            f"{user}@{host}",
            cmd,
        ]
        out = subprocess.run(argv, capture_output=True, timeout=15, check=True).stdout
        return _decode(out)

    return run


def _num(value: str | None) -> float | None:
    return float(value) if value not in (None, "") else None


def _parse_status(out: str) -> dict:
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    values = dict(zip(_STATUS_FIELDS, lines))
    # signal is the one field we require to consider the read valid; if it's
    # missing or non-numeric the output is garbled -> treat as unavailable.
    signal_dbm = int(float(values["signal"]))
    return {
        "available": True,
        "link_up": values.get("conn_state", "").lower() == "connected",
        "conn_type": values.get("conn_type") or None,
        "operator": values.get("operator") or None,
        "signal_dbm": signal_dbm,
        "rsrp": _num(values.get("rsrp")),
        "sinr": _num(values.get("sinr")),
        "rsrq": _num(values.get("rsrq")),
        "iccid": values.get("iccid") or None,
        "imei": values.get("imei") or None,
    }


def _parse_channel(out: str) -> dict | None:
    """Band + radio channel (EARFCN) from an `AT+QNWINFO` response.

    The modem answers e.g. ``+QNWINFO: "FDD LTE","23415","LTE BAND 20",6300`` —
    access tech, operator (MCCMNC), band, channel. When not camped on a cell it
    answers ``+QNWINFO: No Service`` (no comma fields) -> None. Display-only.
    """
    for line in out.splitlines():
        if "QNWINFO" not in line:
            continue
        payload = line.split(":", 1)[1] if ":" in line else line
        parts = [p.strip().strip('"') for p in payload.split(",")]
        if len(parts) < 4:
            return None
        band = parts[2] or None
        try:
            earfcn: int | None = int(parts[3])
        except ValueError:
            earfcn = None
        if band is None and earfcn is None:
            return None
        return {"band": band, "earfcn": earfcn}
    return None


def _parse_sms(out: str) -> list[dict]:
    """Parse `gsmctl -S -l all` blocks into messages, newest first.

    Blocks are dash-delimited; each carries Index/Date/Sender/Text/Status, and a
    Text body can span multiple lines until the Status line. The router lists
    oldest-first by index, so we reverse for newest-first.

    A message longer than one SMS is split by the network into several
    single-segment messages (concatenated SMS); the router lists each segment as
    its own block, all sharing one Sender and Date. Left as-is the continuation
    reads as a separate message, so we stitch consecutive same-sender, same-Date
    blocks back into one. Segments join with no separator — the split falls
    mid-stream, even mid-word (e.g. "App Store o" + "r Google Play") — while
    genuine line breaks inside a single block are kept as newlines.
    """
    blocks: list[dict] = []
    cur: dict = {}
    text_lines: list[str] = []
    in_text = False
    for line in out.splitlines():
        if line.startswith("Index:"):
            cur = {"index": int(line.split(":", 1)[1].strip())}
            text_lines, in_text = [], False
        elif line.startswith("Date:"):
            cur["ts"] = line.split(":", 1)[1].strip()  # "YYYY-MM-DD HH:MM:SS"
            in_text = False
        elif line.startswith("Sender:"):
            cur["sender"] = line.split(":", 1)[1].strip()
            in_text = False
        elif line.startswith("Text:"):
            text_lines = [line.split(":", 1)[1].lstrip()]
            in_text = True
        elif line.startswith("Status:"):
            cur["text"] = "\n".join(text_lines)
            in_text = False
            if "index" in cur:
                blocks.append(cur)
        elif line.startswith("---"):
            in_text = False
        elif in_text:
            text_lines.append(line)

    # Stitch concatenated-SMS segments: a block that shares the previous block's
    # sender and timestamp is its continuation, not a new message.
    merged: list[dict] = []
    for block in blocks:
        prev = merged[-1] if merged else None
        if prev and block["sender"] == prev["sender"] and block.get("ts") == prev.get("ts"):
            prev["text"] += block["text"]
        else:
            merged.append(block)
    for block in merged:
        block["text"] = block["text"].rstrip()

    merged.reverse()
    return merged


class RouterClient:
    def __init__(self, host: str, user: str = "root", runner=None):
        self._run = runner or _ssh_runner(host, user)

    def status(self) -> dict:
        """Connection state, carrier type, operator, signal, identifiers."""
        try:
            return _parse_status(self._run(_STATUS_CMD))
        except (subprocess.SubprocessError, OSError, ValueError, KeyError) as exc:
            log.warning("router status unavailable: %s", exc)
            return {"available": False}

    def counters(self, iface: str) -> int | None:
        """Cumulative odometer = bytes sent + received on ``iface``.

        Returns None when the router is unreachable or the output is partial,
        so the poller skips the tick rather than recording a bogus delta.
        """
        try:
            out = self._run(f"gsmctl -e {iface}; gsmctl -r {iface}")
            nums = [int(ln.strip()) for ln in out.splitlines() if ln.strip()]
            if len(nums) < 2:
                return None
            return nums[0] + nums[1]
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            log.warning("router counters unavailable: %s", exc)
            return None

    def channel(self) -> dict | None:
        """Serving-cell band and radio channel (EARFCN) for display.

        ``{"band": "LTE BAND 20", "earfcn": 6300}``, or None when the router is
        unreachable or not camped on a cell. Read-only — never reconfigures the
        radio. Cheap enough to fold into the poll (one AT command over SSH).
        """
        try:
            return _parse_channel(self._run("gsmctl -A 'AT+QNWINFO'"))
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            log.warning("router channel unavailable: %s", exc)
            return None

    def sms_inbox(self) -> list[dict]:
        """The inbox as `{index, sender, ts, text}`, newest first; [] on failure."""
        try:
            return _parse_sms(self._run("gsmctl -S -l all"))
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            log.warning("router SMS unavailable: %s", exc)
            return []

    def restart_modem(self) -> dict:
        """Restart the cellular connection (`gsmctl -D`); keeps the router up."""
        return self._control("gsmctl -D")

    def reboot(self) -> dict:
        """Full router reboot. Drops the uplink the remote view rides on for
        ~1-2 min; the ssh call may not return cleanly, which we treat as ok."""
        return self._control("reboot")

    def _control(self, cmd: str) -> dict:
        try:
            self._run(cmd)
            return {"ok": True}
        except (subprocess.SubprocessError, OSError) as exc:
            log.warning("router control %r failed: %s", cmd, exc)
            return {"ok": False}
