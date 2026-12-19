"""Share reel lists through a small Cloudflare Worker that commits to GitHub.

The Worker holds the GitHub token; this module only talks to the Worker. Point it
at your deployment with ``SUGARSCRAPER_FEED_URL`` (or ``remote.json``), otherwise
sharing stays off and every call is a no-op.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__, browser

# Deployed Worker that holds the GitHub token. Override with
# SUGARSCRAPER_FEED_URL or ~/.sugar-scraper/remote.json; leave empty to disable.
DEFAULT_FEED_URL = "https://sugar-feed.fishstall.net"

# Only these handles use the shared feed; every other account stays local.
SHARED_ACCOUNTS = frozenset({"angelina.zhq"})

CONFIG_NAME = "remote.json"
USER_AGENT = f"sugarScraper/{__version__}"
TIMEOUT = 20.0

_SHORTCODE = re.compile(r"[A-Za-z0-9_-]{5,20}")
_DISABLED = {"1", "true", "yes", "on"}


class RemoteError(RuntimeError):
    """The shared feed could not be read or updated."""


@dataclass(frozen=True)
class PublishResult:
    added: int
    total: int


def feed_base_url() -> str | None:
    override = os.environ.get("SUGARSCRAPER_FEED_URL", "").strip()
    if override:
        return override.rstrip("/")
    url = str(_read_config().get("feed_url") or "").strip()
    if url:
        return url.rstrip("/")
    return DEFAULT_FEED_URL.rstrip("/") or None


def publish_key() -> str:
    override = os.environ.get("SUGARSCRAPER_FEED_KEY", "").strip()
    if override:
        return override
    return str(_read_config().get("key") or "").strip()


def enabled() -> bool:
    if os.environ.get("SUGARSCRAPER_NO_REMOTE", "").strip().lower() in _DISABLED:
        return False
    return feed_base_url() is not None


def is_shared(username: str) -> bool:
    """True only for the handles allowed to use the shared feed."""
    return username.strip().lower() in SHARED_ACCOUNTS


def enabled_for(username: str) -> bool:
    return enabled() and is_shared(username)


def config_path() -> Path:
    return browser.APP_DIR / CONFIG_NAME


def _read_config() -> dict[str, Any]:
    try:
        payload = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _feed_url(username: str) -> str:
    base = feed_base_url()
    if not base:
        raise RemoteError("The shared feed is not configured.")
    handle = urllib.parse.quote(username.strip(), safe="")
    return f"{base}/feeds/{handle}"


def pull(username: str, *, timeout: float = TIMEOUT) -> dict[str, Any] | None:
    """Fetch and sanitize the shared feed for one account.

    Returns ``None`` when sharing is off or the feed does not exist yet.
    """
    if not enabled_for(username):
        return None
    request = urllib.request.Request(
        _feed_url(username),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise RemoteError(f"Could not read the shared feed: HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise RemoteError(f"Could not read the shared feed: {exc}") from exc
    return sanitize(username, payload)


def publish(
    username: str,
    payload: dict[str, Any] | None,
    *,
    timeout: float = TIMEOUT,
) -> PublishResult:
    """Send the local archive so the Worker can union it into the shared feed."""
    if not enabled_for(username):
        return PublishResult(added=0, total=0)
    records = sanitize_records(username, payload)
    if not records:
        return PublishResult(added=0, total=0)

    body = json.dumps({"username": username, "reels": records}).encode("utf-8")
    headers = {"User-Agent": USER_AGENT, "Content-Type": "application/json"}
    key = publish_key()
    if key:
        headers["X-Publish-Key"] = key

    request = urllib.request.Request(
        _feed_url(username),
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "ignore")[:200]
        except Exception:
            pass
        message = f"Could not publish to the shared feed: HTTP {exc.code}"
        if detail:
            message = f"{message} {detail}"
        raise RemoteError(message) from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise RemoteError(f"Could not publish to the shared feed: {exc}") from exc

    if not isinstance(result, dict):
        raise RemoteError("The shared feed returned an unexpected response.")
    return PublishResult(
        added=int(result.get("added") or 0),
        total=int(result.get("total") or 0),
    )


def sanitize(username: str, payload: Any) -> dict[str, Any] | None:
    """Return a clean feed payload, or ``None`` if it is not an object."""
    if not isinstance(payload, dict):
        return None
    records = sanitize_records(username, payload)
    return {"username": username, "count": len(records), "reels": records}


def sanitize_records(username: str, payload: Any) -> list[dict[str, Any]]:
    raw = payload.get("reels", []) if isinstance(payload, dict) else []
    seen: set[str] = set()
    records: list[dict[str, Any]] = []
    for record in raw:
        if not isinstance(record, dict):
            continue
        code = str(record.get("shortcode") or "")
        if not _SHORTCODE.fullmatch(code) or code in seen:
            continue
        seen.add(code)
        kind = "post" if str(record.get("kind") or "") == "post" else "reel"
        segment = "p" if kind == "post" else "reel"
        clean: dict[str, Any] = {
            "shortcode": code,
            "kind": kind,
            "url": f"https://www.instagram.com/{username}/{segment}/{code}/",
            "taken_at": record.get("taken_at") if isinstance(record.get("taken_at"), int) else None,
            "posted_at": record.get("posted_at")
            if isinstance(record.get("posted_at"), str)
            else None,
            "estimated": bool(record.get("estimated")),
        }
        thumb = record.get("thumbnail_url")
        if isinstance(thumb, str) and thumb.startswith("https://"):
            clean["thumbnail_url"] = thumb
        records.append(clean)
    return records
