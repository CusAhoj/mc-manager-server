"""Device registry, authorization, rate limiting and session routing."""

from __future__ import annotations

import time

import pytest

from bot.permissions import (
    AccessControl,
    NotAuthorizedError,
    RateLimitedError,
    RemoteDisabledError,
)
from bot.registry import OFFLINE_THRESHOLD_SECONDS, DeviceRegistry
from bot.sessions import SessionTracker
from shared.audit import AuditLog


def _info(device_id="dev-1", name="Main-PC", os_type="Windows"):
    return {
        "device_id": device_id,
        "device_name": name,
        "os_type": os_type,
        "os_version": "11",
        "architecture": "x64",
        "app_version": "1.0.0",
        "hostname": "host",
    }


class TestDeviceRegistry:
    def test_register_creates_device(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        device = registry.register(_info())
        assert device.device_name == "Main-PC"
        assert device.is_online

    def test_registration_persists(self, tmp_path):
        path = tmp_path / "devices.json"
        DeviceRegistry(path).register(_info())
        assert DeviceRegistry(path).get("dev-1").device_name == "Main-PC"

    def test_reregistration_updates_metadata(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info())
        updated = dict(_info(), app_version="1.2.0", os_version="11 (build 22631)")
        device = registry.register(updated)
        assert device.app_version == "1.2.0"
        assert device.os_version == "11 (build 22631)"

    def test_bot_rename_survives_reregistration(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info())
        registry.rename("dev-1", "Renamed-PC")
        registry.register(_info())
        assert registry.get("dev-1").device_name == "Renamed-PC"

    def test_offline_after_threshold(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        device = registry.register(_info())
        device.last_seen = time.time() - OFFLINE_THRESHOLD_SECONDS - 10
        assert not device.is_online
        assert device.status_text == "Offline"

    def test_heartbeat_marks_online(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        device = registry.register(_info())
        device.last_seen = time.time() - 1000
        assert registry.heartbeat("dev-1")
        assert registry.get("dev-1").is_online

    def test_heartbeat_for_unknown_device(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        assert not registry.heartbeat("ghost")

    def test_resolve_by_name_is_case_insensitive(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info())
        assert registry.resolve("main-pc").device_id == "dev-1"
        assert registry.resolve("MAIN-PC").device_id == "dev-1"

    def test_resolve_by_id(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info())
        assert registry.resolve("dev-1").device_name == "Main-PC"

    def test_resolve_unknown_returns_none(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        assert registry.resolve("ghost") is None

    def test_duplicate_name_is_refused(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info("dev-1", "Main-PC"))
        registry.register(_info("dev-2", "Second-PC"))
        with pytest.raises(ValueError, match="already exists"):
            registry.rename("dev-2", "Main-PC")

    def test_rename_to_same_name_is_allowed(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info())
        assert registry.rename("dev-1", "Main-PC")

    def test_multiple_devices(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info("dev-1", "Main-PC", "Windows"))
        registry.register(_info("dev-2", "Second-PC", "Windows"))
        registry.register(_info("dev-3", "MacBook", "macOS"))
        assert len(registry.all()) == 3
        assert len(registry.online()) == 3

    def test_devices_sort_by_name(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info("dev-1", "Zulu"))
        registry.register(_info("dev-2", "Alpha"))
        assert [d.device_name for d in registry.all()] == ["Alpha", "Zulu"]

    def test_disable_excludes_from_online(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info())
        registry.set_enabled("dev-1", False)
        assert not registry.get("dev-1").is_online
        assert registry.get("dev-1").status_text == "Disabled"
        assert registry.online() == []

    def test_remove(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        registry.register(_info())
        assert registry.remove("dev-1")
        assert registry.get("dev-1") is None
        assert not registry.remove("dev-1")

    def test_monitor_selection_persists(self, tmp_path):
        path = tmp_path / "devices.json"
        registry = DeviceRegistry(path)
        registry.register(_info())
        registry.set_monitor("dev-1", 2)
        assert DeviceRegistry(path).get("dev-1").selected_monitor == 2

    def test_corrupt_file_does_not_crash(self, tmp_path):
        path = tmp_path / "devices.json"
        path.write_text("{not valid json", encoding="utf-8")
        assert DeviceRegistry(path).all() == []

    def test_unknown_fields_are_ignored(self, tmp_path):
        import json

        path = tmp_path / "devices.json"
        payload = {"dev-1": dict(_info(), from_a_future_version="x")}
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert DeviceRegistry(path).get("dev-1").device_name == "Main-PC"

    def test_last_seen_never(self, tmp_path):
        registry = DeviceRegistry(tmp_path / "devices.json")
        device = registry.register(_info())
        device.last_seen = 0
        assert device.last_seen_iso == "never"


class _FakeUser:
    def __init__(self, user_id: int):
        self.id = user_id

    def __str__(self) -> str:
        return f"user#{self.id}"


class _FakeCommand:
    def __init__(self, name: str):
        self.name = name


class _FakeInteraction:
    def __init__(self, user_id: int, command: str = "devices"):
        self.user = _FakeUser(user_id)
        self.command = _FakeCommand(command)


class TestAccessControl:
    @pytest.fixture
    def access(self, tmp_path) -> AccessControl:
        return AccessControl(
            authorized_users=[111],
            audit=AuditLog(tmp_path / "audit.jsonl"),
            rate_limit_per_minute=3,
        )

    def test_authorized_user_passes(self, access):
        access.check_interaction(_FakeInteraction(111))

    def test_unauthorized_user_is_refused(self, access):
        with pytest.raises(NotAuthorizedError):
            access.check_interaction(_FakeInteraction(999))

    def test_unauthorized_attempt_is_audited(self, access, tmp_path):
        with pytest.raises(NotAuthorizedError):
            access.check_interaction(_FakeInteraction(999))
        entries = AuditLog(tmp_path / "audit.jsonl").tail(5)
        assert any(e["action"].startswith("denied:") for e in entries)

    def test_string_user_ids_are_normalised(self, tmp_path):
        access = AccessControl(authorized_users=["111"], audit=AuditLog(tmp_path / "a.jsonl"))
        assert access.is_authorized(111)

    def test_empty_allowlist_refuses_everyone(self, tmp_path):
        access = AccessControl(authorized_users=[], audit=AuditLog(tmp_path / "a.jsonl"))
        assert not access.is_authorized(111)

    def test_rate_limit_triggers(self, access):
        for _ in range(3):
            access.check_interaction(_FakeInteraction(111))
        with pytest.raises(RateLimitedError):
            access.check_interaction(_FakeInteraction(111))

    def test_rate_limit_is_per_user(self, tmp_path):
        access = AccessControl(
            authorized_users=[111, 222],
            audit=AuditLog(tmp_path / "a.jsonl"),
            rate_limit_per_minute=1,
        )
        access.check_interaction(_FakeInteraction(111))
        access.check_interaction(_FakeInteraction(222))
        with pytest.raises(RateLimitedError):
            access.check_interaction(_FakeInteraction(111))

    def test_killswitch_blocks_commands(self, access):
        access.remote_enabled = False
        with pytest.raises(RemoteDisabledError):
            access.check_interaction(_FakeInteraction(111, "screen"))

    def test_killswitch_command_still_works(self, access):
        access.remote_enabled = False
        access.check_interaction(_FakeInteraction(111, "killswitch"))

    def test_help_works_while_disabled(self, access):
        access.remote_enabled = False
        access.check_interaction(_FakeInteraction(111, "help"))

    def test_authorization_is_checked_before_the_killswitch(self, access):
        access.remote_enabled = False
        with pytest.raises(NotAuthorizedError):
            access.check_interaction(_FakeInteraction(999, "killswitch"))


class TestSessionTracker:
    def test_key_is_stable_and_unique(self):
        tracker = SessionTracker()
        assert tracker.key(1, "dev-a") == tracker.key(1, "dev-a")
        assert tracker.key(1, "dev-a") != tracker.key(2, "dev-a")
        assert tracker.key(1, "dev-a") != tracker.key(1, "dev-b")

    def test_open_and_resolve_single_session(self):
        tracker = SessionTracker()
        key = tracker.key(1, "dev-a")
        tracker.open(user_id=1, device_id="dev-a", device_name="Main-PC", session_id=key)
        assert tracker.resolve(1, None).device_id == "dev-a"

    def test_resolve_requires_a_device_when_ambiguous(self):
        """Two devices must never share or be confused for one session."""
        tracker = SessionTracker()
        for device_id, name in (("dev-a", "Main-PC"), ("dev-b", "MacBook")):
            tracker.open(
                user_id=1,
                device_id=device_id,
                device_name=name,
                session_id=tracker.key(1, device_id),
            )
        assert tracker.resolve(1, None) is None
        assert tracker.resolve(1, "MacBook").device_id == "dev-b"
        assert tracker.resolve(1, "Main-PC").device_id == "dev-a"

    def test_sessions_are_per_user(self):
        tracker = SessionTracker()
        tracker.open(
            user_id=1, device_id="dev-a", device_name="PC", session_id=tracker.key(1, "dev-a")
        )
        assert tracker.resolve(2, None) is None
        assert tracker.for_user(2) == []

    def test_resolve_unknown_device_returns_none(self):
        tracker = SessionTracker()
        tracker.open(
            user_id=1, device_id="dev-a", device_name="PC", session_id=tracker.key(1, "dev-a")
        )
        assert tracker.resolve(1, "Nonexistent") is None

    def test_close(self):
        tracker = SessionTracker()
        key = tracker.key(1, "dev-a")
        tracker.open(user_id=1, device_id="dev-a", device_name="PC", session_id=key)
        assert tracker.close(key)
        assert tracker.resolve(1, None) is None
        assert not tracker.close(key)

    def test_close_device_drops_all_its_sessions(self):
        tracker = SessionTracker()
        for user_id in (1, 2):
            tracker.open(
                user_id=user_id,
                device_id="dev-a",
                device_name="PC",
                session_id=tracker.key(user_id, "dev-a"),
            )
        assert tracker.close_device("dev-a") == 2
        assert tracker.for_user(1) == []

    def test_at_limit(self):
        tracker = SessionTracker(max_per_user=2)
        for index in range(2):
            tracker.open(
                user_id=1,
                device_id=f"dev-{index}",
                device_name=f"PC{index}",
                session_id=tracker.key(1, f"dev-{index}"),
            )
        assert tracker.at_limit(1)
        assert not tracker.at_limit(2)
