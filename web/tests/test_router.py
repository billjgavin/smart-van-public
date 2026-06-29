"""RouterClient — gsmctl/SSH access to the RUT955 (U1).

Fixtures are the real RutOS 6.06 `gsmctl` output captured live from the van's
router on 2026-06-23, so the parsers are pinned to the actual format, not a
guess. The client mirrors RUT955Client (gps.py): an injected runner, one ssh
round-trip per logical read, and a defensive parse that degrades to an
unavailable/empty result rather than raising.
"""

import subprocess

from vanweb.router import RouterClient

# --- Captured live formats ------------------------------------------------

# gsmctl -q;-W;-Z;-M;-g;-j;-t;-o;-J;-i  (one value per line, command order)
STATUS_OUT = """\
-75
-106
14.7
-13.000000
registered (home)
connected
LTE
vodafone UK
89441000304899861617
865546046376154
"""

# gsmctl -e <iface>; gsmctl -r <iface>  (bytes sent, bytes received)
COUNTERS_OUT = "563918509\n5826985775\n"

# gsmctl -S -l all  — oldest first, dash-delimited, multi-line Text bodies.
SMS_OUT = """\
Index: 1
Date: 2026-05-01 14:08:13
Sender: Talkmobile
Text: Welcome to Talkmobile. Download My Talkmobile from the Apple App Store o
Status: read
------------------------------
Index: 2
Date: 2026-05-01 14:08:13
Sender: Talkmobile
Text: r Google Play Store.
Status: read
------------------------------
Index: 3
Date: 2026-06-23 09:30:00
Sender: 2READ
Text: Your verification code is 563394.

Status: new
------------------------------
"""


def test_decode_renders_latin1_pound_sign():
    # The live router emits SMS text as latin-1 (GBP sign = byte 0xA3), which
    # crashed a UTF-8 decode and silently emptied the inbox. Decode must not raise.
    from vanweb.router import _decode

    assert _decode(b"earn up to \xa315 in Amazon vouchers") == "earn up to £15 in Amazon vouchers"


def _fake_runner(table):
    """Dispatch canned output by matching a substring of the issued command."""

    def run(cmd: str) -> str:
        for needle, output in table.items():
            if needle in cmd:
                if isinstance(output, Exception):
                    raise output
                return output
        raise AssertionError(f"unexpected command: {cmd!r}")

    return run


def _client(table):
    return RouterClient("host", runner=_fake_runner(table))


# --- status() -------------------------------------------------------------


class TestStatus:
    def test_parses_canned_status(self):
        st = _client({"gsmctl -q": STATUS_OUT}).status()
        assert st["available"] is True
        assert st["link_up"] is True  # conn state == "connected"
        assert st["conn_type"] == "LTE"
        assert st["operator"] == "vodafone UK"
        assert st["signal_dbm"] == -75
        assert st["rsrp"] == -106.0
        assert st["sinr"] == 14.7
        assert st["rsrq"] == -13.0
        assert st["iccid"] == "89441000304899861617"
        assert st["imei"] == "865546046376154"

    def test_disconnected_link(self):
        out = STATUS_OUT.replace("connected", "disconnected")
        assert _client({"gsmctl -q": out}).status()["link_up"] is False

    def test_failure_is_unavailable_not_raise(self):
        # Covers AE2: a router that won't answer must not raise.
        st = _client({"gsmctl -q": subprocess.TimeoutExpired("ssh", 8)}).status()
        assert st == {"available": False}

    def test_garbled_output_is_unavailable(self):
        st = _client({"gsmctl -q": "garbage\n"}).status()
        assert st == {"available": False}


# --- counters() -----------------------------------------------------------


class TestCounters:
    def test_sums_sent_and_received_into_odometer(self):
        odo = _client({"gsmctl -e": COUNTERS_OUT}).counters("wwan0")
        assert odo == 563918509 + 5826985775

    def test_failure_returns_none(self):
        odo = _client({"gsmctl -e": OSError("boom")}).counters("wwan0")
        assert odo is None

    def test_partial_output_returns_none(self):
        odo = _client({"gsmctl -e": "563918509\n"}).counters("wwan0")
        assert odo is None


# --- sms_inbox() ----------------------------------------------------------


class TestSmsInbox:
    def test_parses_messages_newest_first(self):
        msgs = _client({"gsmctl -S -l all": SMS_OUT}).sms_inbox()
        # The two Talkmobile blocks are one concatenated SMS -> stitched into one,
        # so the inbox is two messages (index 3, then the merged index 1).
        assert [m["index"] for m in msgs] == [3, 1]  # newest (highest index) first
        newest = msgs[0]
        assert newest["sender"] == "2READ"
        assert newest["ts"] == "2026-06-23 09:30:00"
        assert newest["text"] == "Your verification code is 563394."

    def test_stitches_concatenated_sms_segments(self):
        # The network split this message across index 1 ("...App Store o") and
        # index 2 ("r Google Play Store.") — same sender, same Date. It must read
        # as one message, joined mid-word, not two.
        msgs = _client({"gsmctl -S -l all": SMS_OUT}).sms_inbox()
        talk = [m for m in msgs if m["sender"] == "Talkmobile"]
        assert len(talk) == 1
        assert talk[0]["text"] == (
            "Welcome to Talkmobile. Download My Talkmobile from the "
            "Apple App Store or Google Play Store."
        )

    def test_keeps_newlines_within_a_single_message(self):
        # A genuine line break inside one SMS block is preserved (not concatenated
        # the way segments are), and a different sender is never merged in.
        out = (
            "Index: 7\nDate: 2026-06-24 08:00:00\nSender: Mum\n"
            "Text: line one\nline two\nStatus: read\n"
            "------------------------------\n"
        )
        (msg,) = _client({"gsmctl -S -l all": out}).sms_inbox()
        assert msg["text"] == "line one\nline two"

    def test_same_sender_different_time_not_merged(self):
        # Two real messages from one sender at different times stay separate.
        out = (
            "Index: 1\nDate: 2026-06-01 10:00:00\nSender: Bank\nText: First.\nStatus: read\n"
            "------------------------------\n"
            "Index: 2\nDate: 2026-06-02 10:00:00\nSender: Bank\nText: Second.\nStatus: read\n"
            "------------------------------\n"
        )
        msgs = _client({"gsmctl -S -l all": out}).sms_inbox()
        assert [m["text"] for m in msgs] == ["Second.", "First."]  # newest first

    def test_empty_inbox_returns_empty_list(self):
        # Covers AE5: an empty inbox is a calm [], not an error.
        assert _client({"gsmctl -S -l all": ""}).sms_inbox() == []

    def test_failure_returns_empty_list(self):
        msgs = _client({"gsmctl -S -l all": OSError("boom")}).sms_inbox()
        assert msgs == []


# --- channel() ------------------------------------------------------------


class TestChannel:
    def test_parses_band_and_earfcn(self):
        out = '+QNWINFO: "FDD LTE","23415","LTE BAND 20",6300\n\nOK\n'
        ch = _client({"AT+QNWINFO": out}).channel()
        assert ch == {"band": "LTE BAND 20", "earfcn": 6300}

    def test_no_service_returns_none(self):
        ch = _client({"AT+QNWINFO": "+QNWINFO: No Service\n\nOK\n"}).channel()
        assert ch is None

    def test_failure_returns_none(self):
        ch = _client({"AT+QNWINFO": OSError("boom")}).channel()
        assert ch is None


# --- controls -------------------------------------------------------------


class TestControls:
    def test_restart_modem_invokes_shutdown_and_reports_ok(self):
        seen = {}

        def run(cmd):
            seen["cmd"] = cmd
            return ""

        assert RouterClient("host", runner=run).restart_modem() == {"ok": True}
        assert "gsmctl -D" in seen["cmd"]

    def test_reboot_invokes_reboot_and_reports_ok(self):
        seen = {}

        def run(cmd):
            seen["cmd"] = cmd
            return ""

        assert RouterClient("host", runner=run).reboot() == {"ok": True}
        assert "reboot" in seen["cmd"]

    def test_control_failure_reports_not_ok_not_raise(self):
        c = _client({"gsmctl -D": OSError("boom"), "reboot": OSError("boom")})
        assert c.restart_modem() == {"ok": False}
        assert c.reboot() == {"ok": False}
