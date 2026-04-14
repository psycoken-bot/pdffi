"""Auto-update mechanism: check GitHub Releases for new versions."""
from __future__ import annotations

import json
import logging
import urllib.request
from dataclasses import dataclass

log = logging.getLogger("pdfeditor.updater")

APP_VERSION = "0.1.0"
GITHUB_REPO = "your-org/pdf-editor"  # Update with actual repo
RELEASES_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


@dataclass
class UpdateInfo:
    available: bool = False
    current_version: str = APP_VERSION
    latest_version: str = ""
    download_url: str = ""
    release_notes: str = ""


def check_for_updates() -> UpdateInfo:
    """Check GitHub Releases API for a newer version."""
    info = UpdateInfo()
    try:
        req = urllib.request.Request(
            RELEASES_URL,
            headers={"Accept": "application/vnd.github.v3+json", "User-Agent": "PDFEditor"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        tag = data.get("tag_name", "")
        latest = tag.lstrip("v")
        info.latest_version = latest
        info.release_notes = data.get("body", "")

        # Find Windows installer asset
        for asset in data.get("assets", []):
            name = asset.get("name", "")
            if name.endswith(".exe") and "Setup" in name:
                info.download_url = asset.get("browser_download_url", "")
                break

        # Compare versions
        if _version_tuple(latest) > _version_tuple(APP_VERSION):
            info.available = True
            log.info("Update available: %s -> %s", APP_VERSION, latest)
        else:
            log.info("Up to date: %s", APP_VERSION)

    except Exception as exc:
        log.debug("Update check failed: %s", exc)

    return info


def _version_tuple(version: str) -> tuple[int, ...]:
    """Parse a version string into a comparable tuple."""
    try:
        return tuple(int(p) for p in version.split("."))
    except (ValueError, AttributeError):
        return (0,)
