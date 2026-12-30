"""Persist the ordered reel list in JSON, CSV and plain text, one folder per account."""

from __future__ import annotations

import csv
import io
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import browser
from .collect import Reel

LINKS_JSON = "links.json"
LINKS_CSV = "links.csv"
LINKS_TXT = "links.txt"
SENT_JSON = "sent.json"
STATE_JSON = "state.json"

_UNSAFE = re.compile(r"[^a-z0-9._-]+")


def account_dir(username: str) -> Path:
    """Return the folder that holds one account's archive."""
    return browser.DATA_DIR / _safe_name(username)


def _safe_name(username: str) -> str:
    cleaned = _UNSAFE.sub("_", username.strip().lower()).strip("_")
    return cleaned or "account"


def save(reels: list[Reel], username: str, *, merge: bool = False) -> list[Path]:
    browser.ensure_dirs()
    _migrate_legacy()

    records = [reel.to_dict() for reel in reels]
    if merge:
        records = _merge_with_existing(records, username)
    else:
        records.sort(key=_sort_key)

    return _write_payload(_make_payload(username, records), username)


def save_payload(payload: dict[str, Any] | None, username: str) -> list[Path]:
    """Write an already-merged payload, such as one pulled from the shared feed."""
    browser.ensure_dirs()
    _migrate_legacy()
    records = []
    if isinstance(payload, dict):
        records = [record for record in payload.get("reels", []) if isinstance(record, dict)]
    records.sort(key=_sort_key)
    return _write_payload(_make_payload(username, records), username)


def merge_remote(
    local_payload: dict[str, Any] | None,
    remote_payload: dict[str, Any] | None,
    username: str,
) -> dict[str, Any]:
    """Union a shared feed into the local archive.

    Local records win; a remote record only adds a missing shortcode or fills in
    fields the local record lacks (such as a resolved date or cover URL).
    """
    local = _records_of(local_payload)
    remote = _records_of(remote_payload)

    by_code: dict[str, dict[str, Any]] = {}
    for record in local:
        code = record.get("shortcode")
        if isinstance(code, str) and code:
            by_code[code] = dict(record)
    for record in remote:
        code = record.get("shortcode")
        if not isinstance(code, str) or not code:
            continue
        base = by_code.get(code)
        if base is None:
            by_code[code] = _canonical(record, username)
            continue
        for key, value in record.items():
            if base.get(key) in (None, "", [], {}) and value not in (None, "", [], {}):
                base[key] = value
        if base.get("taken_at") is None and record.get("taken_at") is not None:
            base["taken_at"] = record["taken_at"]
            base["posted_at"] = record.get("posted_at")
            base["estimated"] = bool(record.get("estimated"))
        elif (
            base.get("estimated")
            and not record.get("estimated")
            and record.get("taken_at") is not None
        ):
            # Prefer an exact date over a shortcode-estimated one.
            base["taken_at"] = record["taken_at"]
            base["posted_at"] = record.get("posted_at")
            base["estimated"] = False

    records = list(by_code.values())
    records.sort(key=_sort_key)
    return _make_payload(username, records)


def _records_of(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    return [record for record in payload.get("reels", []) if isinstance(record, dict)]


def _canonical(record: dict[str, Any], username: str) -> dict[str, Any]:
    code = str(record.get("shortcode") or "")
    clean: dict[str, Any] = {
        "shortcode": code,
        "url": f"https://www.instagram.com/{username}/reel/{code}/",
        "taken_at": record.get("taken_at") if isinstance(record.get("taken_at"), int) else None,
        "posted_at": record.get("posted_at") if isinstance(record.get("posted_at"), str) else None,
        "estimated": bool(record.get("estimated")),
    }
    thumb = record.get("thumbnail_url")
    if isinstance(thumb, str) and thumb.startswith("https://"):
        clean["thumbnail_url"] = thumb
    return clean


def _make_payload(username: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "username": username,
        "scraped_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(records),
        "reels": records,
    }


def _write_payload(payload: dict[str, Any], username: str) -> list[Path]:
    records = payload["reels"]
    data_dir = account_dir(username)
    data_dir.mkdir(parents=True, exist_ok=True)

    json_path = data_dir / LINKS_JSON
    _atomic_write(json_path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

    txt_path = data_dir / LINKS_TXT
    _atomic_write(
        txt_path,
        "\n".join(record.get("url", "") for record in records) + ("\n" if records else ""),
    )

    csv_path = data_dir / LINKS_CSV
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["index", "posted_at", "estimated", "shortcode", "url"])
    for index, record in enumerate(records, start=1):
        writer.writerow(
            [
                index,
                record.get("posted_at") or "",
                "yes" if record.get("estimated") else "no",
                record.get("shortcode", ""),
                record.get("url", ""),
            ]
        )
    _atomic_write(csv_path, buffer.getvalue())

    _set_active(username)
    return [json_path, csv_path, txt_path]


def _merge_with_existing(
    records: list[dict[str, Any]],
    username: str,
) -> list[dict[str, Any]]:
    existing = load(username)
    if not existing:
        return records

    by_code: dict[str, dict[str, Any]] = {}
    for record in existing.get("reels", []):
        code = record.get("shortcode")
        if isinstance(code, str) and code:
            by_code[code] = record
    for record in records:
        code = record.get("shortcode")
        if not isinstance(code, str) or not code:
            continue
        previous = by_code.get(code)
        if previous and not record.get("thumbnail_url"):
            thumb = previous.get("thumbnail_url")
            if thumb:
                record["thumbnail_url"] = thumb
        by_code[code] = record

    merged = list(by_code.values())
    merged.sort(key=_sort_key)
    return merged


def _sort_key(record: dict[str, Any]) -> tuple[int, int]:
    ts = record.get("taken_at")
    return (0, -ts) if isinstance(ts, int) else (1, 0)


def load(username: str | None = None) -> dict[str, Any] | None:
    """Load one account's archive.

    With no ``username``, load the most recently used account. Falls back to the
    bundled seed archive when that account has not been synced yet.
    """
    _migrate_legacy()
    if username is None:
        username = active_username()
    if not username:
        return None

    path = account_dir(username) / LINKS_JSON
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))

    seed = _seed_payload()
    if seed and _same_account(str(seed.get("username") or ""), username):
        return seed
    return None


def active_username() -> str | None:
    """Return the last account the user worked with, or the seed account."""
    _migrate_legacy()
    last = _read_state().get("last_username")
    if isinstance(last, str) and last:
        return last
    seed = _seed_payload()
    if seed:
        name = seed.get("username")
        if isinstance(name, str) and name:
            return name
    return None


def shortcodes(payload: dict[str, Any] | None) -> set[str]:
    if not payload:
        return set()
    return {
        record["shortcode"]
        for record in payload.get("reels", [])
        if isinstance(record.get("shortcode"), str)
    }


def sent_path(username: str) -> Path:
    """Return the file that holds the shortcodes this account marked as sent."""
    return account_dir(username) / SENT_JSON


def load_sent(username: str) -> set[str]:
    """Return the shortcodes marked as sent for one account."""
    try:
        payload = json.loads(sent_path(username).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    codes = payload.get("shortcodes") if isinstance(payload, dict) else payload
    if not isinstance(codes, list):
        return set()
    return {code for code in codes if isinstance(code, str) and code}


def save_sent(username: str, codes: set[str]) -> None:
    browser.ensure_dirs()
    _atomic_write(
        sent_path(username),
        json.dumps({"shortcodes": sorted(codes)}, indent=2) + "\n",
    )


def _same_account(left: str, right: str) -> bool:
    return left.strip().lower() == right.strip().lower()


def _seed_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "seed" / LINKS_JSON


def _seed_payload() -> dict[str, Any] | None:
    seed = _seed_path()
    if not seed.exists():
        return None
    try:
        payload = json.loads(seed.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _state_path() -> Path:
    return browser.DATA_DIR / STATE_JSON


def _read_state() -> dict[str, Any]:
    try:
        payload = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _set_active(username: str) -> None:
    browser.ensure_dirs()
    state = _read_state()
    if state.get("last_username") == username:
        return
    state["last_username"] = username
    _atomic_write(_state_path(), json.dumps(state, indent=2) + "\n")


def _migrate_legacy() -> None:
    """Move the old single ``data/links.json`` into its per-account folder."""
    data_dir = browser.DATA_DIR
    legacy = data_dir / LINKS_JSON
    if not legacy.exists():
        return
    try:
        payload = json.loads(legacy.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        legacy.unlink(missing_ok=True)
        return
    username = payload.get("username") if isinstance(payload, dict) else None
    if not isinstance(username, str) or not username.strip():
        legacy.unlink(missing_ok=True)
        return

    target = account_dir(username)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return

    destination = target / LINKS_JSON
    if destination.exists():
        legacy.unlink(missing_ok=True)
    else:
        try:
            legacy.replace(destination)
        except OSError:
            return

    for name in (LINKS_CSV, LINKS_TXT):
        source = data_dir / name
        if not source.exists():
            continue
        moved = target / name
        try:
            if moved.exists():
                source.unlink(missing_ok=True)
            else:
                source.replace(moved)
        except OSError:
            pass

    if not _read_state().get("last_username"):
        _set_active(username)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def format_table(reels: list[dict[str, Any]], limit: int | None = None) -> str:
    rows = reels if limit is None else reels[:limit]
    if not rows:
        return "(no reels)"

    width = max(len(str(len(reels))), 1)
    lines = [f"{'#'.rjust(width)}  {'posted (UTC)'.ljust(17)}  url"]
    for index, reel in enumerate(rows, start=1):
        posted = reel.get("posted_at")
        if posted:
            posted = posted.replace("T", " ").replace("Z", "")[:16]
            if reel.get("estimated"):
                posted = f"~{posted}"
        else:
            posted = "unknown"
        lines.append(f"{str(index).rjust(width)}  {posted.ljust(17)}  {reel.get('url', '')}")
    return "\n".join(lines)
