"""Remember what has already been downloaded, per account.

The history is kept next to the archive so the app can tell, from its own
records, that a reel or a photo post has already been saved.  Nothing here
reads the downloads folder: entries are written when a download succeeds and
read back by the list and the history window.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import browser

VERSION = 1
MODES = ("video", "audio", "images")
_LOCK = threading.Lock()


def current_path() -> Path:
    """Where the history file lives (one file for every account)."""
    return browser.DATA_DIR / "history.json"


def _empty() -> dict[str, Any]:
    return {"version": VERSION, "accounts": {}}


def _read() -> dict[str, Any]:
    path = current_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(payload, dict):
        return _empty()
    accounts = payload.get("accounts")
    if not isinstance(accounts, dict):
        accounts = {}
    return {"version": VERSION, "accounts": accounts}


def _write(payload: dict[str, Any]) -> None:
    path = current_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8"
    )
    temporary.replace(path)


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load(account: str) -> list[dict[str, Any]]:
    """Every entry recorded for ``account``, newest first."""
    with _LOCK:
        payload = _read()
    items = payload["accounts"].get(account) or []
    entries = [dict(item) for item in items if isinstance(item, dict)]
    entries.sort(key=lambda item: str(item.get("at") or ""), reverse=True)
    return entries


def entries(account: str, *, mode: str | None = None) -> list[dict[str, Any]]:
    items = load(account)
    if mode is None:
        return items
    return [item for item in items if item.get("mode") == mode]


def has(account: str, shortcode: str, mode: str | None = None) -> bool:
    """True when ``shortcode`` was already downloaded (for ``mode``).

    A photo post recorded as ``images`` counts as downloaded for the images
    button; a reel recorded as ``video`` counts for the video button.
    """
    code = str(shortcode or "")
    if not code:
        return False
    for item in load(account):
        if str(item.get("shortcode") or "") != code:
            continue
        if mode is None or item.get("mode") == mode:
            return True
    return False


def add(
    account: str,
    record: dict[str, Any],
    files: Iterable[Any],
    *,
    mode: str = "video",
    at: str | None = None,
) -> dict[str, Any] | None:
    """Record a finished download.  Returns the stored entry."""
    code = str(record.get("shortcode") or "")
    if not code:
        return None
    stored = [str(Path(str(item))) for item in files if str(item or "")]
    entry = {
        "shortcode": code,
        "kind": str(record.get("kind") or "reel"),
        "url": str(record.get("url") or ""),
        "posted_at": str(record.get("posted_at") or ""),
        "thumbnail_url": str(record.get("thumbnail_url") or ""),
        "mode": mode if mode in MODES else "video",
        "files": stored,
        "count": len(stored),
        "at": at or _timestamp(),
    }
    with _LOCK:
        payload = _read()
        items = payload["accounts"].setdefault(account, [])
        for index, item in enumerate(items):
            if (
                str(item.get("shortcode") or "") == code
                and item.get("mode") == entry["mode"]
            ):
                items[index] = entry
                break
        else:
            items.append(entry)
        _write(payload)
    return entry


def forget(account: str, shortcode: str, mode: str | None = None) -> int:
    """Drop entries for one shortcode.  Returns how many were removed."""
    code = str(shortcode or "")
    if not code:
        return 0
    with _LOCK:
        payload = _read()
        items = payload["accounts"].get(account) or []
        keep = [
            item
            for item in items
            if not (
                str(item.get("shortcode") or "") == code
                and (mode is None or item.get("mode") == mode)
            )
        ]
        removed = len(items) - len(keep)
        if removed:
            payload["accounts"][account] = keep
            _write(payload)
    return removed


def clear(account: str) -> int:
    """Forget everything for ``account``.  Returns how many were removed."""
    with _LOCK:
        payload = _read()
        items = payload["accounts"].pop(account, []) or []
        if items:
            _write(payload)
    return len(items)


def total(account: str) -> int:
    return len(load(account))
