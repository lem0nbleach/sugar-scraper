"""Read the user's real Firefox cookies so an existing Instagram login can be reused."""

from __future__ import annotations

import configparser
import os
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class FirefoxSession:
    profile: Path
    cookies: list[dict[str, Any]]

    @property
    def has_login(self) -> bool:
        return any(cookie["name"] == "sessionid" for cookie in self.cookies)


def _roots() -> list[Path]:
    home = Path.home()
    roots = [
        home / ".mozilla" / "firefox",
        home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
        home / "snap" / "firefox" / "common" / ".mozilla" / "firefox",
        home / "Library" / "Application Support" / "Firefox",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(Path(appdata) / "Mozilla" / "Firefox")
    return [root for root in roots if (root / "profiles.ini").is_file()]


def _profiles(root: Path) -> list[Path]:
    parser = configparser.RawConfigParser()
    try:
        text = (root / "profiles.ini").read_text(encoding="utf-8", errors="ignore")
        parser.read_string(text)
    except (configparser.Error, OSError):
        return []

    default: str | None = None
    for section in parser.sections():
        if section.startswith("Install") and parser.has_option(section, "Default"):
            default = parser.get(section, "Default")

    profiles: list[Path] = []
    for section in parser.sections():
        if not section.startswith("Profile") or not parser.has_option(section, "Path"):
            continue
        raw = parser.get(section, "Path")
        relative = parser.getint(section, "IsRelative", fallback=1) == 1
        profile = (root / raw) if relative else Path(raw).expanduser()
        if not profile.is_dir():
            continue
        if default is not None and raw == default:
            profiles.insert(0, profile)
        else:
            profiles.append(profile)
    return profiles


def _read_cookies(db: Path) -> list[dict[str, Any]]:
    if not db.is_file():
        return []

    with tempfile.TemporaryDirectory(prefix="sugar-firefox-") as tmp:
        copied = Path(tmp) / db.name
        try:
            shutil.copy2(db, copied)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(db) + suffix)
                if sidecar.is_file():
                    shutil.copy2(sidecar, Path(str(copied) + suffix))
        except OSError:
            return []

        connection = sqlite3.connect(copied)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                "SELECT * FROM moz_cookies WHERE host = ? OR host LIKE ?",
                ("instagram.com", "%.instagram.com"),
            ).fetchall()
        except sqlite3.Error:
            return []
        finally:
            connection.close()

    cookies: list[dict[str, Any]] = []
    now = int(time.time())
    for row in rows:
        keys = row.keys()

        if "isPartitionedAttributeSet" in keys and row["isPartitionedAttributeSet"]:
            continue
        expiry = int(row["expiry"] or 0)
        if expiry and expiry < now:
            continue
        name = row["name"]
        value = row["value"]
        if not name or value is None:
            continue

        cookie: dict[str, Any] = {
            "name": name,
            "value": value,
            "domain": row["host"],
            "path": row["path"] or "/",
            "expires": expiry if expiry else -1,
            "httpOnly": bool(row["isHttpOnly"]) if "isHttpOnly" in keys else False,
            "secure": bool(row["isSecure"]) if "isSecure" in keys else False,
        }

        same_site = int(row["sameSite"] or 0) if "sameSite" in keys else 0
        if same_site == 1:
            cookie["sameSite"] = "Lax"
        elif same_site == 2:
            cookie["sameSite"] = "Strict"
        cookies.append(cookie)

    return cookies


def find_session() -> FirefoxSession | None:
    """Return the first Firefox profile that has an Instagram login."""
    for root in _roots():
        for profile in _profiles(root):
            cookies = _read_cookies(profile / "cookies.sqlite")
            if not cookies:
                continue
            session = FirefoxSession(profile=profile, cookies=cookies)
            if session.has_login:
                return session
    return None
