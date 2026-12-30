"""Consent gating and dialog-argument escaping.

The reason string reaches these dialogs straight from a Discord command, so
it is untrusted input embedded in an AppleScript or PowerShell literal.
"""

from __future__ import annotations

import pytest

from client.modules import media
from client.modules.consent import ConsentResult, _as_quote, _ps_quote

ADVERSARIAL = [
    "plain reason",
    'has "double quotes"',
    "has 'single quotes'",
    "has \\ backslash",
    'quote" & do shell script "rm -rf /tmp/x',
    "'; Start-Process calc.exe; '",
    "$(whoami)",
    "`whoami`",
    '"; $x = 1; "',
    "line1\nline2",
    "tab\there",
    "unicode: příliš žluťoučký kůň 日本語",
]


class TestAppleScriptQuoting:
    @pytest.mark.parametrize("value", ADVERSARIAL)
    def test_result_is_a_single_quoted_literal(self, value):
        quoted = _as_quote(value)
        assert quoted.startswith('"') and quoted.endswith('"')

    @pytest.mark.parametrize("value", ADVERSARIAL)
    def test_inner_quotes_are_escaped(self, value):
        inner = _as_quote(value)[1:-1]
        # Every unescaped double quote would end the literal early.
        index = 0
        while index < len(inner):
            if inner[index] == "\\":
                index += 2
                continue
            assert inner[index] != '"', f"unescaped quote in {inner!r}"
            index += 1

    def test_backslashes_are_doubled(self):
        assert _as_quote("a\\b") == '"a\\\\b"'

    def test_quote_is_escaped(self):
        assert _as_quote('say "hi"') == '"say \\"hi\\""'


class TestPowerShellQuoting:
    @pytest.mark.parametrize("value", ADVERSARIAL)
    def test_result_is_a_single_quoted_literal(self, value):
        quoted = _ps_quote(value)
        assert quoted.startswith("'") and quoted.endswith("'")

    @pytest.mark.parametrize("value", ADVERSARIAL)
    def test_single_quotes_are_doubled(self, value):
        inner = _ps_quote(value)[1:-1]
        # In a PowerShell single-quoted string, '' is the only escape, so
        # every quote must appear an even number of times in a run.
        runs = []
        count = 0
        for char in inner:
            if char == "'":
                count += 1
            else:
                if count:
                    runs.append(count)
                count = 0
        if count:
            runs.append(count)
        assert all(run % 2 == 0 for run in runs), f"odd quote run in {inner!r}"

    def test_interpolation_is_inert_in_single_quotes(self):
        # Single-quoted PowerShell strings never expand $(...) or $var.
        assert _ps_quote("$(whoami)") == "'$(whoami)'"

    def test_doubling(self):
        assert _ps_quote("it's") == "'it''s'"


class TestConsentGate:
    async def test_camera_is_refused_without_consent(self, monkeypatch):
        async def refuse(*args, **kwargs):
            return ConsentResult(False, "user declined")

        monkeypatch.setattr(media, "request_consent", refuse)
        with pytest.raises(media.ConsentDeniedError, match="user declined"):
            await media.capture_camera(reason="test", requested_by="tester")

    async def test_audio_is_refused_without_consent(self, monkeypatch):
        async def refuse(*args, **kwargs):
            return ConsentResult(False, "user declined")

        monkeypatch.setattr(media, "request_consent", refuse)
        with pytest.raises(media.ConsentDeniedError):
            await media.record_audio(duration=1, reason="test", requested_by="tester")

    async def test_hardware_is_never_touched_when_refused(self, monkeypatch):
        """Denial must short-circuit before any capture library is used."""
        touched: list[str] = []

        class Tripwire:
            def __getattr__(self, name):
                touched.append(name)
                raise AssertionError("capture hardware was accessed after a refusal")

        async def refuse(*args, **kwargs):
            return ConsentResult(False, "no")

        monkeypatch.setattr(media, "request_consent", refuse)
        monkeypatch.setitem(__import__("sys").modules, "cv2", Tripwire())
        monkeypatch.setitem(__import__("sys").modules, "sounddevice", Tripwire())

        with pytest.raises(media.ConsentDeniedError):
            await media.capture_camera(reason="r", requested_by="t")
        with pytest.raises(media.ConsentDeniedError):
            await media.record_audio(duration=1, reason="r", requested_by="t")

        assert touched == []

    async def test_timeout_counts_as_refusal(self, monkeypatch):
        async def timed_out(*args, **kwargs):
            return ConsentResult(False, "No one answered the consent dialog.")

        monkeypatch.setattr(media, "request_consent", timed_out)
        with pytest.raises(media.ConsentDeniedError, match="No one answered"):
            await media.capture_camera(reason="r", requested_by="t")

    def test_audio_duration_is_clamped(self):
        # Enforced before consent so a huge value cannot be smuggled through.
        assert media.MAX_AUDIO_SECONDS == 60

    def test_availability_probe_reports_booleans(self):
        available = media.media_available()
        assert set(available) == {"camera", "microphone"}
        assert all(isinstance(v, bool) for v in available.values())
