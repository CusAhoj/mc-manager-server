"""Tests for autostart command building (platform-independent parts)."""

from __future__ import annotations

from pathlib import Path

from installer import autostart


def test_program_args_agent_only():
    assert autostart._program_args(False) == ["-m", "client.main"]


def test_program_args_both_runs_the_combined_service():
    assert autostart._program_args(True) == ["-m", "run_service"]


def test_windows_launcher_cds_into_the_project(monkeypatch):
    root = Path("/opt/remote pc")  # a space, to confirm it stays quoted
    monkeypatch.setattr(autostart, "_project_root", lambda: root)
    monkeypatch.setattr(autostart, "_windows_executable", lambda: r"C:\py\pythonw.exe")

    body = autostart._windows_launcher_body(run_both=True)

    assert f'cd /d "{root}"' in body
    assert '"C:\\py\\pythonw.exe" -m run_service' in body
    # start detaches so no console lingers, and Windows wants CRLF line endings.
    assert body.startswith("@echo off\r\n")
    assert body.strip().endswith("-m run_service")
    assert 'start ""' in body


def test_windows_launcher_agent_only_variant(monkeypatch):
    monkeypatch.setattr(autostart, "_project_root", lambda: Path("/srv/app"))
    monkeypatch.setattr(autostart, "_windows_executable", lambda: "py.exe")
    body = autostart._windows_launcher_body(run_both=False)
    assert "-m client.main" in body
    assert "run_service" not in body
