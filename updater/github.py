"""GitHub Releases client.

Only release assets published by the configured repository are considered,
every download is checked against a SHA-256 manifest signed into the release,
and nothing downloaded is ever executed directly.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from shared.platform_utils import get_platform_tag
from shared.version import Version, is_newer

log = logging.getLogger("updater.github")

GITHUB_API = "https://api.github.com"
USER_AGENT = "RemotePCManager-Updater"
DOWNLOAD_TIMEOUT = 600
MANIFEST_NAME = "manifest.json"

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class UpdateError(RuntimeError):
    pass


@dataclass
class ReleaseAsset:
    name: str
    download_url: str
    size: int
    content_type: str


@dataclass
class Release:
    version: str
    tag: str
    name: str
    body: str
    prerelease: bool
    assets: list[ReleaseAsset]

    def find_asset(self, platform_tag: str) -> ReleaseAsset | None:
        """Find the installer asset for a platform, e.g. 'macos-arm64'."""
        for asset in self.assets:
            if platform_tag in asset.name.lower():
                return asset
        return None

    def manifest_asset(self) -> ReleaseAsset | None:
        for asset in self.assets:
            if asset.name.lower() == MANIFEST_NAME:
                return asset
        return None


def _validate_repo(repository: str) -> str:
    """Reject anything that is not a plain owner/name pair.

    Guards against a tampered config redirecting update downloads elsewhere.
    """
    repo = (repository or "").strip().strip("/")
    if not _REPO_RE.match(repo):
        raise UpdateError(f"Invalid GitHub repository {repository!r}; expected 'owner/name'.")
    return repo


class GitHubUpdater:
    def __init__(
        self,
        repository: str,
        current_version: str,
        channel: str = "stable",
        token: str | None = None,
    ):
        self.repository = _validate_repo(repository)
        self.current_version = current_version
        self.channel = channel
        self._token = token

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def fetch_releases(self, limit: int = 20) -> list[Release]:
        url = f"{GITHUB_API}/repos/{self.repository}/releases?per_page={limit}"
        timeout = aiohttp.ClientTimeout(total=30)
        try:
            async with (
                aiohttp.ClientSession(timeout=timeout) as session,
                session.get(url, headers=self._headers()) as response,
            ):
                if response.status == 404:
                    raise UpdateError(
                        f"Repository {self.repository} has no releases, or "
                        f"it is private and no token is configured."
                    )
                if response.status == 403:
                    raise UpdateError(
                        "GitHub rate limit reached. Try again later, or "
                        "configure github.token in the agent config."
                    )
                if response.status != 200:
                    raise UpdateError(f"GitHub returned HTTP {response.status} for {url}")
                payload = await response.json()
        except aiohttp.ClientError as exc:
            raise UpdateError(f"Could not reach GitHub: {exc}") from exc
        except TimeoutError as exc:
            raise UpdateError("Timed out contacting GitHub.") from exc

        releases = []
        for entry in payload:
            if entry.get("draft"):
                continue
            tag = entry.get("tag_name", "")
            try:
                version = str(Version.parse(tag))
            except ValueError:
                log.debug("Skipping release with non-semver tag %r", tag)
                continue
            releases.append(
                Release(
                    version=version,
                    tag=tag,
                    name=entry.get("name") or tag,
                    body=entry.get("body") or "",
                    prerelease=bool(entry.get("prerelease")),
                    assets=[
                        ReleaseAsset(
                            name=asset["name"],
                            download_url=asset["browser_download_url"],
                            size=asset.get("size", 0),
                            content_type=asset.get("content_type", ""),
                        )
                        for asset in entry.get("assets", [])
                    ],
                )
            )
        return releases

    async def check_for_update(self) -> dict:
        """Compare the newest eligible release against the running version."""
        releases = await self.fetch_releases()
        if not releases:
            return {
                "update_available": False,
                "current_version": self.current_version,
                "latest_version": None,
                "channel": self.channel,
                "reason": "no releases found",
            }

        eligible = [
            release for release in releases if self.channel == "beta" or not release.prerelease
        ]
        if not eligible:
            return {
                "update_available": False,
                "current_version": self.current_version,
                "latest_version": None,
                "channel": self.channel,
                "reason": f"no releases on the {self.channel} channel",
            }

        latest = max(eligible, key=lambda r: Version.parse(r.version))
        platform_tag = get_platform_tag()
        asset = latest.find_asset(platform_tag)

        available = is_newer(latest.version, self.current_version)
        result = {
            "update_available": available and asset is not None,
            "current_version": self.current_version,
            "latest_version": latest.version,
            "channel": self.channel,
            "platform_tag": platform_tag,
            "release_notes": latest.body[:1500],
            "asset_name": asset.name if asset else None,
            "asset_size": asset.size if asset else 0,
        }
        if available and asset is None:
            result["reason"] = f"Release v{latest.version} has no asset for {platform_tag}."
        return result

    async def download_asset(
        self, asset: ReleaseAsset, destination: Path, progress_every: int = 5
    ) -> Path:
        """Stream a release asset to disk."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        timeout = aiohttp.ClientTimeout(total=DOWNLOAD_TIMEOUT)
        headers = {**self._headers(), "Accept": "application/octet-stream"}

        try:
            async with (
                aiohttp.ClientSession(timeout=timeout) as session,
                session.get(asset.download_url, headers=headers) as response,
            ):
                if response.status != 200:
                    raise UpdateError(f"Download failed with HTTP {response.status}: {asset.name}")
                downloaded = 0
                last_logged = 0
                with open(destination, "wb") as f:
                    async for chunk in response.content.iter_chunked(65536):
                        f.write(chunk)
                        downloaded += len(chunk)
                        if asset.size:
                            percent = downloaded * 100 // asset.size
                            if percent >= last_logged + progress_every * 4:
                                last_logged = percent
                                log.info("Downloading %s: %d%%", asset.name, percent)
        except aiohttp.ClientError as exc:
            destination.unlink(missing_ok=True)
            raise UpdateError(f"Download failed: {exc}") from exc
        except TimeoutError as exc:
            destination.unlink(missing_ok=True)
            raise UpdateError("Download timed out.") from exc

        if asset.size and destination.stat().st_size != asset.size:
            destination.unlink(missing_ok=True)
            raise UpdateError(
                f"Downloaded {destination.stat().st_size} bytes but the "
                f"release says the asset is {asset.size} bytes."
            )
        return destination

    async def fetch_manifest(self, release: Release) -> dict[str, str]:
        """Fetch the release's SHA-256 manifest: {asset_name: hex_digest}."""
        asset = release.manifest_asset()
        if asset is None:
            raise UpdateError(
                f"Release v{release.version} has no {MANIFEST_NAME}, so the "
                f"download cannot be verified. Refusing to install it."
            )

        timeout = aiohttp.ClientTimeout(total=60)
        headers = {**self._headers(), "Accept": "application/octet-stream"}
        try:
            async with (
                aiohttp.ClientSession(timeout=timeout) as session,
                session.get(asset.download_url, headers=headers) as response,
            ):
                if response.status != 200:
                    raise UpdateError(f"Could not fetch {MANIFEST_NAME}: HTTP {response.status}")
                raw = await response.text()
        except (TimeoutError, aiohttp.ClientError) as exc:
            raise UpdateError(f"Could not fetch {MANIFEST_NAME}: {exc}") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise UpdateError(f"{MANIFEST_NAME} is not valid JSON.") from exc

        checksums = data.get("sha256") if isinstance(data, dict) else None
        if not isinstance(checksums, dict) or not checksums:
            raise UpdateError(
                f"{MANIFEST_NAME} has no 'sha256' section mapping asset names to digests."
            )
        return {str(k): str(v).lower() for k, v in checksums.items()}

    async def get_release(self, version: str) -> Release | None:
        for release in await self.fetch_releases(limit=50):
            if release.version == version:
                return release
        return None
