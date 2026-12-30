"""First-run permission checks.

Nothing here probes real hardware: the camera and microphone checks are
patched, so the suite never activates a device or opens a settings pane.
"""

from __future__ import annotations

import pytest

from client import firstrun
from shared.platform_utils import OSType, get_os_type


class TestProbes:
    def test_screen_recording_returns_a_verdict(self):
        granted, detail = firstrun.check_screen_recording()
        assert isinstance(granted, bool)
        assert detail

    def test_non_macos_screen_check_is_permissive(self, monkeypatch):
        monkeypatch.setattr(firstrun, "get_os_type", lambda: OSType.WINDOWS)
        granted, _ = firstrun.check_screen_recording()
        assert granted

    def test_full_disk_access_returns_a_verdict(self):
        granted, detail = firstrun.check_full_disk_access()
        assert isinstance(granted, bool)
        assert detail

    def test_media_library_probe(self):
        granted, detail = firstrun.check_media_libraries()
        assert isinstance(granted, bool)
        assert detail

    def test_camera_probe_reports_missing_library(self, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "cv2":
                raise ImportError("not installed")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        granted, detail = firstrun.check_camera()
        assert not granted
        assert "requirements-media" in detail

    def test_microphone_probe_reports_missing_library(self, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "sounddevice":
                raise ImportError("not installed")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        granted, detail = firstrun.check_microphone()
        assert not granted
        assert "requirements-media" in detail


class TestReportAssembly:
    def test_sweep_without_hardware_probes(self, monkeypatch):
        """probe_hardware=False must not call the camera or microphone."""
        called: list[str] = []

        def tripwire_camera():
            called.append("camera")
            return True, "should not happen"

        def tripwire_mic():
            called.append("microphone")
            return True, "should not happen"

        monkeypatch.setattr(firstrun, "check_camera", tripwire_camera)
        monkeypatch.setattr(firstrun, "check_microphone", tripwire_mic)

        checks = firstrun.run_all_checks(probe_hardware=False)
        assert called == []
        assert {c.key for c in checks} >= {"screen", "media_libs", "disk"}

    def test_sweep_with_probes_includes_devices(self, monkeypatch):
        monkeypatch.setattr(firstrun, "check_media_libraries", lambda: (True, "installed"))
        monkeypatch.setattr(firstrun, "check_camera", lambda: (True, "ok"))
        monkeypatch.setattr(firstrun, "check_microphone", lambda: (True, "ok"))

        keys = {c.key for c in firstrun.run_all_checks(probe_hardware=True)}
        assert "camera" in keys
        assert "microphone" in keys

    def test_device_probes_are_skipped_without_libraries(self, monkeypatch):
        monkeypatch.setattr(firstrun, "check_media_libraries", lambda: (False, "missing"))
        keys = {c.key for c in firstrun.run_all_checks(probe_hardware=True)}
        assert "camera" not in keys
        assert "microphone" not in keys

    def test_screen_is_required_and_media_is_optional(self, monkeypatch):
        monkeypatch.setattr(firstrun, "check_media_libraries", lambda: (True, "installed"))
        monkeypatch.setattr(firstrun, "check_camera", lambda: (False, "denied"))
        monkeypatch.setattr(firstrun, "check_microphone", lambda: (False, "denied"))

        checks = {c.key: c for c in firstrun.run_all_checks(probe_hardware=True)}
        assert not checks["screen"].optional
        assert checks["camera"].optional
        assert checks["microphone"].optional
        assert checks["disk"].optional

    def test_every_check_explains_itself(self):
        for check in firstrun.run_all_checks(probe_hardware=False):
            assert check.title
            assert check.why
            assert check.detail

    @pytest.mark.skipif(get_os_type() is not OSType.MACOS, reason="macOS-specific guidance")
    def test_macos_screen_check_mentions_restarting(self):
        checks = {c.key: c for c in firstrun.run_all_checks(probe_hardware=False)}
        joined = " ".join(checks["screen"].instructions).lower()
        assert "restart" in joined


class TestMarker:
    def test_marker_round_trip(self, tmp_path, monkeypatch):
        monkeypatch.setattr(firstrun, "get_config_dir", lambda: tmp_path)
        assert not firstrun.has_run_before()
        firstrun.mark_completed()
        assert firstrun.has_run_before()
        assert "Delete this file" in firstrun.marker_path().read_text()

    def test_startup_is_skipped_once_completed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(firstrun, "get_config_dir", lambda: tmp_path)
        firstrun.mark_completed()

        called: list[str] = []
        monkeypatch.setattr(firstrun, "interactive_setup", lambda *a, **k: called.append("ran"))
        firstrun.maybe_run_on_startup()
        assert called == []

    def test_headless_startup_does_not_prompt(self, tmp_path, monkeypatch):
        """A LaunchAgent has no terminal; it must log instead of blocking."""
        monkeypatch.setattr(firstrun, "get_config_dir", lambda: tmp_path)

        called: list[str] = []
        monkeypatch.setattr(firstrun, "interactive_setup", lambda *a, **k: called.append("ran"))

        class NotATerminal:
            def isatty(self):
                return False

        monkeypatch.setattr(firstrun.sys, "stdin", NotATerminal())
        firstrun.maybe_run_on_startup()

        assert called == []
        assert firstrun.has_run_before()


class TestSettingsPanes:
    def test_open_is_attempted_for_known_keys(self, monkeypatch):
        invoked: list[list[str]] = []

        def fake_run(argv, **kwargs):
            invoked.append(argv)

            class Result:
                returncode = 0

            return Result()

        monkeypatch.setattr(firstrun.subprocess, "run", fake_run)
        monkeypatch.setattr(firstrun, "get_os_type", lambda: OSType.MACOS)

        assert firstrun.open_settings_pane("screen")
        assert invoked
        assert "Privacy_ScreenCapture" in invoked[0][-1]

    def test_unknown_key_opens_nothing(self, monkeypatch):
        invoked: list = []
        monkeypatch.setattr(firstrun.subprocess, "run", lambda *a, **k: invoked.append(a))
        assert not firstrun.open_settings_pane("not-a-permission")
        assert invoked == []

    def test_windows_uses_ms_settings(self, monkeypatch):
        invoked: list[list[str]] = []

        def fake_run(argv, **kwargs):
            invoked.append(argv)

            class Result:
                returncode = 0

            return Result()

        monkeypatch.setattr(firstrun.subprocess, "run", fake_run)
        monkeypatch.setattr(firstrun, "get_os_type", lambda: OSType.WINDOWS)

        assert firstrun.open_settings_pane("camera")
        assert "ms-settings:privacy-webcam" in invoked[0][-1]

    def test_failure_to_open_is_not_fatal(self, monkeypatch):
        def explode(*args, **kwargs):
            raise OSError("no such command")

        monkeypatch.setattr(firstrun.subprocess, "run", explode)
        monkeypatch.setattr(firstrun, "get_os_type", lambda: OSType.MACOS)
        assert not firstrun.open_settings_pane("screen")
