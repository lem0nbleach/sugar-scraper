"""Scan the app's downloads folder for downloaded reel videos and audio."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import browser

VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
AUDIO_SUFFIXES = {".mp3", ".m4a", ".aac", ".wav", ".opus", ".ogg"}


def media_kind(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix in VIDEO_SUFFIXES:
        return "video"
    if suffix in AUDIO_SUFFIXES:
        return "audio"
    return None


def format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    if size < 1024 * 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{size / (1024 * 1024 * 1024):.2f} GB"


def scan_downloads(root: Path | None = None) -> list[dict[str, Any]]:
    """Return download entries as plain dicts.

    Account folders are laid out as ``<account>/video/*.mp4`` and
    ``<account>/audio/*.mp3``. Loose media files directly in the downloads
    root are included with an empty account name.
    """
    base = Path(root) if root is not None else browser.DOWNLOAD_DIR
    if not base.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(path: Path, account: str, kind: str) -> None:
        try:
            if not path.is_file() or path.name.startswith("."):
                return
            stat = path.stat()
        except OSError:
            return
        key = str(path)
        if key in seen:
            return
        seen.add(key)
        entries.append(
            {
                "path": path,
                "account": account,
                "kind": kind,
                "shortcode": path.stem,
                "name": path.name,
                "suffix": path.suffix.lower(),
                "size": int(stat.st_size),
                "mtime": float(stat.st_mtime),
            }
        )

    try:
        children = list(base.iterdir())
    except OSError:
        return []

    for child in children:
        if child.name.startswith("."):
            continue
        if child.is_file():
            kind = media_kind(child)
            if kind is not None:
                add(child, "", kind)
            continue
        if not child.is_dir():
            continue
        account = child.name
        for kind in ("video", "audio"):
            folder = child / kind
            if not folder.is_dir():
                continue
            try:
                files = list(folder.iterdir())
            except OSError:
                continue
            for path in files:
                if path.is_file() and media_kind(path) is not None:
                    add(path, account, kind)
        try:
            extras = list(child.iterdir())
        except OSError:
            extras = []
        for path in extras:
            if not path.is_file():
                continue
            kind = media_kind(path)
            if kind is not None:
                add(path, account, kind)
    return entries
