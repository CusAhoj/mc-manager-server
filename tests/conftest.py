"""Shared pytest fixtures."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from shared.config import Config  # noqa: E402
from shared.crypto import MessageCipher, generate_shared_secret  # noqa: E402


@pytest.fixture
def shared_secret() -> str:
    return generate_shared_secret()


@pytest.fixture
def cipher(shared_secret: str) -> MessageCipher:
    return MessageCipher(shared_secret)


@pytest.fixture
def config(tmp_path: Path, shared_secret: str) -> Config:
    cfg = Config(tmp_path / "config.yaml")
    cfg.set("security.shared_secret", shared_secret)
    cfg.set("device.device_name", "Test-Device")
    cfg.set("discord.control_channel_id", 1234567890)
    cfg.set("discord.authorized_users", [111222333])
    return cfg


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    """An isolated directory for file-operation tests."""
    root = tmp_path / "sandbox"
    root.mkdir()
    return root


@pytest.fixture(autouse=True)
def never_prompt_for_real_consent(monkeypatch):
    """Stop any test from opening a real dialog or using real hardware.

    The consent prompt is a blocking native dialog on the developer's own
    machine, and granting it would switch on the camera or microphone. Tests
    that need a specific answer patch client.modules.media.request_consent
    themselves; this guard makes the unpatched default a refusal.
    """
    from client.modules import consent as consent_module

    async def _refuse(device_kind, reason, requested_by, timeout=0):
        return consent_module.ConsentResult(False, "consent prompts are disabled during tests")

    monkeypatch.setattr(consent_module, "request_consent", _refuse)

    import client.modules.media as media_module

    monkeypatch.setattr(media_module, "request_consent", _refuse)
