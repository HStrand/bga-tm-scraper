"""
Checks GitHub for a newer release of the desktop client.

Each release carries a version.json asset ({"version": "vYYYY.MM.DD.HHMM", "url": "..."}),
written by the release script. A release without it, or any failure to fetch it, means
"no update": the check must never get in the way of scraping.
"""

import logging
import re
from typing import Optional, Tuple

import requests

logger = logging.getLogger(__name__)

RELEASES_URL = "https://github.com/HStrand/bga-tm-scraper/releases"
VERSION_URL = RELEASES_URL + "/latest/download/version.json"
DOWNLOAD_URL = RELEASES_URL + "/latest"

_VERSION = re.compile(r"^v(\d{4})\.(\d{2})\.(\d{2})\.(\d{4})$")


def parse_version(version) -> Optional[Tuple[int, ...]]:
    """vYYYY.MM.DD.HHMM as a comparable tuple; None for anything else (a -dev build, None)."""
    match = _VERSION.match(version) if isinstance(version, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def newer_release(current_version, document) -> Optional[dict]:
    """The release in a version.json document if it is newer than the running build, else None."""
    if not isinstance(document, dict):
        return None
    current = parse_version(current_version)
    latest = parse_version(document.get("version"))
    if current is None or latest is None or latest <= current:
        return None
    url = document.get("url")
    if not isinstance(url, str) or not url.startswith(RELEASES_URL + "/"):
        url = DOWNLOAD_URL
    return {"version": document["version"], "url": url}


def check_for_update(current_version, timeout: float = 10) -> Optional[dict]:
    """{"version", "url"} when GitHub has a newer release than current_version, else None."""
    try:
        response = requests.get(VERSION_URL, timeout=timeout)
        if response.status_code != 200:
            logger.info(f"Update check: no version.json on the latest release (HTTP {response.status_code})")
            return None
        return newer_release(current_version, response.json())
    except Exception as e:
        logger.info(f"Update check failed: {e}")
        return None
