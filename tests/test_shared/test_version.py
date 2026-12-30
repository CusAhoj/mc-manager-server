"""Semantic version parsing and ordering."""

from __future__ import annotations

import pytest

from shared.version import Version, is_newer


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1.2.3", (1, 2, 3, None)),
        ("v1.2.3", (1, 2, 3, None)),
        ("0.0.1", (0, 0, 1, None)),
        ("10.20.30", (10, 20, 30, None)),
        ("1.0.0-beta.1", (1, 0, 0, "beta.1")),
        ("v2.0.0-rc.2", (2, 0, 0, "rc.2")),
    ],
)
def test_parse(raw, expected):
    version = Version.parse(raw)
    assert (version.major, version.minor, version.patch, version.prerelease) == expected


@pytest.mark.parametrize(
    "raw", ["", "1", "1.2", "abc", "1.2.3.4", "v", "1.2.x", "-1.0.0", "01.2.3"]
)
def test_invalid_versions_raise(raw):
    with pytest.raises(ValueError):
        Version.parse(raw)


def test_build_metadata_is_parsed():
    version = Version.parse("1.2.3+build.5")
    assert version.build == "build.5"
    assert version.patch == 3


@pytest.mark.parametrize(
    "lower,higher",
    [
        ("1.0.0", "2.0.0"),
        ("1.0.0", "1.1.0"),
        ("1.0.0", "1.0.1"),
        ("1.9.9", "2.0.0"),
        ("1.0.0-beta.1", "1.0.0"),
        ("1.0.0-alpha", "1.0.0-beta"),
        ("1.0.0-beta.1", "1.0.0-beta.2"),
        ("1.0.0-beta.9", "1.0.0-beta.10"),
        ("0.9.9", "1.0.0"),
    ],
)
def test_ordering(lower, higher):
    assert Version.parse(lower) < Version.parse(higher)
    assert Version.parse(higher) > Version.parse(lower)


def test_equality_ignores_build_metadata():
    assert Version.parse("1.2.3+a") == Version.parse("1.2.3+b")


def test_prerelease_flag():
    assert Version.parse("1.0.0-rc.1").is_prerelease
    assert not Version.parse("1.0.0").is_prerelease


def test_str_roundtrip():
    for raw in ("1.2.3", "1.0.0-beta.1", "2.0.0-rc.1+build.9"):
        assert str(Version.parse(raw)) == raw


def test_is_newer():
    assert is_newer("1.0.1", "1.0.0")
    assert not is_newer("1.0.0", "1.0.0")
    assert not is_newer("0.9.0", "1.0.0")
    assert is_newer("v1.1.0", "1.0.0")


def test_is_newer_handles_garbage_safely():
    # A malformed remote tag must never be treated as an available update.
    assert not is_newer("not-a-version", "1.0.0")
    assert not is_newer("1.0.0", "not-a-version")


def test_sorting_a_release_list():
    versions = ["1.0.0", "1.0.0-beta.1", "2.0.0", "1.10.0", "1.2.0"]
    ordered = [str(v) for v in sorted(Version.parse(v) for v in versions)]
    assert ordered == ["1.0.0-beta.1", "1.0.0", "1.2.0", "1.10.0", "2.0.0"]
