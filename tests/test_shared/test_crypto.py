"""Encryption, device authentication and hashing."""

from __future__ import annotations

import time

import pytest

from shared.crypto import (
    MessageCipher,
    derive_key,
    generate_shared_secret,
    sha256_file,
)


def test_roundtrip(cipher: MessageCipher):
    token = cipher.encrypt("hello world")
    assert cipher.decrypt(token) == "hello world"


def test_ciphertext_is_not_plaintext(cipher: MessageCipher):
    token = cipher.encrypt("sensitive command output")
    assert "sensitive" not in token
    assert "command" not in token


def test_unicode_survives_roundtrip(cipher: MessageCipher):
    text = "Příkaz proběhl úspěšně — 日本語 — 🎉"
    assert cipher.decrypt(cipher.encrypt(text)) == text


def test_wrong_secret_cannot_decrypt():
    first = MessageCipher(generate_shared_secret())
    second = MessageCipher(generate_shared_secret())
    token = first.encrypt("secret payload")
    with pytest.raises(ValueError):
        second.decrypt(token)


def test_tampered_ciphertext_is_rejected(cipher: MessageCipher):
    token = cipher.encrypt("payload")
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(ValueError):
        cipher.decrypt(tampered)


@pytest.mark.slow
def test_expired_payload_is_rejected(cipher: MessageCipher):
    # Fernet records whole-second timestamps, so the sleep must clear the
    # TTL by more than one second for the check to be deterministic.
    token = cipher.encrypt("payload")
    time.sleep(2.2)
    with pytest.raises(ValueError, match="Invalid or expired"):
        cipher.decrypt(token, max_age_seconds=1)


def test_replay_within_window_is_allowed(cipher: MessageCipher):
    token = cipher.encrypt("payload")
    assert cipher.decrypt(token, max_age_seconds=120) == "payload"


def test_device_token_is_deterministic(cipher: MessageCipher):
    assert cipher.device_token("device-a") == cipher.device_token("device-a")


def test_device_token_differs_per_device(cipher: MessageCipher):
    assert cipher.device_token("device-a") != cipher.device_token("device-b")


def test_device_token_verification(cipher: MessageCipher):
    token = cipher.device_token("device-a")
    assert cipher.verify_device_token("device-a", token)
    assert not cipher.verify_device_token("device-b", token)
    assert not cipher.verify_device_token("device-a", "0" * 64)
    assert not cipher.verify_device_token("device-a", "")


def test_device_token_differs_per_secret():
    first = MessageCipher(generate_shared_secret())
    second = MessageCipher(generate_shared_secret())
    assert first.device_token("d") != second.device_token("d")


def test_empty_secret_is_rejected():
    with pytest.raises(ValueError):
        MessageCipher("")


def test_generated_secrets_are_unique_and_long():
    secrets = {generate_shared_secret() for _ in range(50)}
    assert len(secrets) == 50
    assert all(len(s) >= 32 for s in secrets)


def test_derive_key_is_stable():
    secret = generate_shared_secret()
    assert derive_key(secret) == derive_key(secret)


def test_sha256_file(tmp_path):
    path = tmp_path / "data.bin"
    path.write_bytes(b"abc")
    # Known SHA-256 of b"abc".
    assert sha256_file(path) == ("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
