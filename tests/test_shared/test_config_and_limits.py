"""Configuration, rate limiting, audit log and platform detection."""

from __future__ import annotations

import time

from shared.audit import AuditLog
from shared.config import Config
from shared.logging_setup import RedactingFormatter
from shared.platform_utils import (
    Architecture,
    OSType,
    get_architecture,
    get_default_shell,
    get_os_type,
    get_os_version,
    get_platform_tag,
)
from shared.rate_limit import CooldownTracker, RateLimiter


class TestConfig:
    def test_creates_file_with_device_id(self, tmp_path):
        cfg = Config(tmp_path / "config.yaml")
        assert (tmp_path / "config.yaml").exists()
        assert len(cfg.device_id) == 36

    def test_device_id_is_stable_across_loads(self, tmp_path):
        path = tmp_path / "config.yaml"
        first = Config(path).device_id
        assert Config(path).device_id == first

    def test_dotted_get_and_set(self, tmp_path):
        cfg = Config(tmp_path / "config.yaml")
        cfg.set("discord.authorized_users", [1, 2, 3])
        assert cfg.get("discord.authorized_users") == [1, 2, 3]
        assert cfg.get("nothing.here", "fallback") == "fallback"

    def test_values_persist(self, tmp_path):
        path = tmp_path / "config.yaml"
        Config(path).set("device.device_name", "Main-PC")
        assert Config(path).device_name == "Main-PC"

    def test_defaults_merge_into_partial_file(self, tmp_path):
        path = tmp_path / "config.yaml"
        path.write_text("device:\n  device_name: OnlyName\n", encoding="utf-8")
        cfg = Config(path)
        assert cfg.device_name == "OnlyName"
        # A key absent from the file still gets its default.
        assert cfg.get("security.rate_limit_commands_per_minute") == 30

    def test_env_overrides_token(self, tmp_path, monkeypatch):
        cfg = Config(tmp_path / "config.yaml")
        cfg.set("discord.bot_token", "from-file")
        monkeypatch.setenv("DISCORD_BOT_TOKEN", "from-env")
        assert cfg.bot_token == "from-env"

    def test_env_overrides_shared_secret(self, tmp_path, monkeypatch):
        cfg = Config(tmp_path / "config.yaml")
        cfg.set("security.shared_secret", "from-file")
        monkeypatch.setenv("RPCM_SHARED_SECRET", "from-env")
        assert cfg.shared_secret == "from-env"


class TestRateLimiter:
    def test_allows_up_to_limit(self):
        limiter = RateLimiter(max_calls=3, window_seconds=60)
        assert all(limiter.check("user") for _ in range(3))
        assert not limiter.check("user")

    def test_keys_are_independent(self):
        limiter = RateLimiter(max_calls=1, window_seconds=60)
        assert limiter.check("a")
        assert limiter.check("b")
        assert not limiter.check("a")

    def test_window_expiry_restores_capacity(self):
        limiter = RateLimiter(max_calls=1, window_seconds=1)
        assert limiter.check("u")
        assert not limiter.check("u")
        time.sleep(1.05)
        assert limiter.check("u")

    def test_retry_after_is_positive_when_limited(self):
        limiter = RateLimiter(max_calls=1, window_seconds=60)
        limiter.check("u")
        limiter.check("u")
        assert 0 < limiter.retry_after("u") <= 60

    def test_reset(self):
        limiter = RateLimiter(max_calls=1, window_seconds=60)
        limiter.check("u")
        limiter.reset("u")
        assert limiter.check("u")


class TestCooldown:
    def test_blocks_within_cooldown(self):
        tracker = CooldownTracker(cooldown_seconds=5)
        assert tracker.check("dev")
        assert not tracker.check("dev")
        assert tracker.remaining("dev") > 0

    def test_expires(self):
        tracker = CooldownTracker(cooldown_seconds=0.5)
        assert tracker.check("dev")
        time.sleep(0.55)
        assert tracker.check("dev")


class TestAuditLog:
    def test_records_and_tails(self, tmp_path):
        audit = AuditLog(tmp_path / "audit.jsonl")
        audit.record(action="screenshot", user_id=1, device_name="Main-PC")
        audit.record(action="terminal", user_id=1, device_name="Main-PC", success=False)
        entries = audit.tail(10)
        assert len(entries) == 2
        assert entries[0]["action"] == "screenshot"
        assert entries[1]["success"] is False

    def test_tail_limits(self, tmp_path):
        audit = AuditLog(tmp_path / "audit.jsonl")
        for index in range(30):
            audit.record(action=f"cmd{index}")
        assert len(audit.tail(5)) == 5

    def test_tail_on_missing_file(self, tmp_path):
        assert AuditLog(tmp_path / "none.jsonl").tail() == []

    def test_detail_is_truncated(self, tmp_path):
        audit = AuditLog(tmp_path / "audit.jsonl")
        audit.record(action="x", detail="y" * 5000)
        assert len(audit.tail(1)[0]["detail"]) <= 500

    def test_rotation_keeps_newest(self, tmp_path):
        audit = AuditLog(tmp_path / "audit.jsonl", max_entries=10)
        for index in range(25):
            audit.record(action=f"cmd{index}")
        audit.rotate_if_needed()
        entries = audit.tail(50)
        assert len(entries) == 10
        assert entries[-1]["action"] == "cmd24"


class TestRedaction:
    def _format(self, message: str) -> str:
        import logging

        formatter = RedactingFormatter("%(message)s")
        record = logging.LogRecord("t", logging.INFO, "f", 1, message, None, None)
        return formatter.format(record)

    def test_discord_token_is_redacted(self):
        # Built from fragments at runtime so no Discord-token-shaped literal
        # sits in the source, where secret scanners would flag the fake value.
        fake = ".".join(
            ["MTIzNDU2Nzg5MDEyMzQ1Njc4", "GAbCdE", "abcdefghijklmnopqrstuvwxyz1234567"]
        )
        assert fake not in self._format(f"connecting with {fake}")

    def test_keyword_secrets_are_redacted(self):
        assert "hunter2" not in self._format("password=hunter2")
        assert "abc123" not in self._format("api_key: abc123")

    def test_encrypted_payloads_are_redacted(self):
        blob = "gAAAAABm" + "x" * 60
        assert blob not in self._format(f"sending {blob}")

    def test_ordinary_messages_survive(self):
        assert self._format("agent connected") == "agent connected"


class TestPlatformDetection:
    def test_os_type_is_known(self):
        assert get_os_type() in (OSType.WINDOWS, OSType.MACOS, OSType.LINUX)

    def test_architecture_is_known(self):
        assert get_architecture() is not Architecture.UNKNOWN

    def test_platform_tag_shape(self):
        tag = get_platform_tag()
        assert "-" in tag
        prefix, arch = tag.split("-", 1)
        assert prefix in ("windows", "macos", "linux")
        assert arch in ("x64", "arm64", "x86")

    def test_os_version_is_non_empty(self):
        assert get_os_version()

    def test_default_shell_matches_platform(self):
        shell = get_default_shell()
        assert isinstance(shell, list) and len(shell) >= 2
        if get_os_type() is OSType.WINDOWS:
            assert "powershell" in shell[0].lower() or "pwsh" in shell[0].lower()
            assert shell[-1] == "-Command"
        else:
            assert shell[-1] == "-c"
