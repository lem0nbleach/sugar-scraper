"""Check GitHub Releases and hand off to the Windows installer."""

from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import __version__

REPOSITORY = "lem0nbleach/sugar-scraper"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ASSET_NAME = "sugarScraper-Setup.exe"
USER_AGENT = f"sugarScraper/{__version__}"


class UpdateError(RuntimeError):
    """An update could not be checked, downloaded, or started."""


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    page_url: str
    asset_url: str
    asset_name: str
    asset_size: int


def parse_version(value: str) -> tuple[int, ...]:
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", value.strip(), re.IGNORECASE)
    if match is None:
        raise ValueError(f"Not a numeric version: {value!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(latest: str, current: str) -> bool:
    left = parse_version(latest)
    right = parse_version(current)
    width = max(len(left), len(right))
    return left + (0,) * (width - len(left)) > right + (0,) * (width - len(right))


def check_for_update(
    current: str = __version__,
    *,
    timeout: float = 10.0,
) -> Release | None:
    """Return the latest release when it is newer than ``current``."""
    request = urllib.request.Request(
        LATEST_RELEASE_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise UpdateError(f"Could not check for updates: {exc}") from exc

    if not isinstance(payload, dict):
        raise UpdateError("GitHub returned an unexpected response.")

    tag = str(payload.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("GitHub returned a release without a tag.")
    version = tag.lstrip("vV")
    try:
        newer = is_newer(version, current)
    except ValueError as exc:
        raise UpdateError(f"Could not compare versions: {exc}") from exc
    if not newer:
        return None

    assets = payload.get("assets")
    if not isinstance(assets, list):
        assets = []
    asset = next(
        (
            item
            for item in assets
            if str(item.get("name") or "").lower() == ASSET_NAME.lower()
        ),
        None,
    )
    if asset is None:
        raise UpdateError(f"Release {tag} does not include {ASSET_NAME}.")

    asset_url = str(asset.get("browser_download_url") or "")
    if not asset_url.startswith("https://"):
        raise UpdateError(f"Release {tag} has an unsafe download URL.")

    return Release(
        version=version,
        tag=tag,
        page_url=str(payload.get("html_url") or ""),
        asset_url=asset_url,
        asset_name=str(asset.get("name") or ASSET_NAME),
        asset_size=int(asset.get("size") or 0),
    )


def download(
    release: Release,
    directory: Path | None = None,
    *,
    timeout: float = 120.0,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Download the release installer and return its local path."""
    target_dir = directory or Path(tempfile.gettempdir())
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"sugarScraper-{release.version}-Setup.exe"

    request = urllib.request.Request(
        release.asset_url,
        headers={"User-Agent": USER_AGENT},
    )
    done = 0
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            total = int(response.headers.get("Content-Length") or release.asset_size or 0)
            with target.open("wb") as handle:
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total)
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        target.unlink(missing_ok=True)
        raise UpdateError(f"Could not download the update: {exc}") from exc

    if done == 0:
        target.unlink(missing_ok=True)
        raise UpdateError("The update download was empty.")
    if release.asset_size and done != release.asset_size:
        target.unlink(missing_ok=True)
        raise UpdateError(
            f"Downloaded {done} bytes, expected {release.asset_size}; try again."
        )
    return target


def is_installed() -> bool:
    """Return True for the Inno Setup layout, not a portable checkout."""
    if sys.platform != "win32":
        return False
    try:
        root = Path(sys.executable).resolve().parents[2]
    except (IndexError, OSError):
        return False
    return (root / "setup-ok.txt").is_file()


def app_launch_command() -> list[str]:
    """Return the command that starts this GUI after an update."""
    executable = Path(sys.executable)
    gui = executable.with_name("sugar-gui.exe")
    if gui.is_file():
        return [str(gui)]
    pythonw = executable.with_name("pythonw.exe")
    if pythonw.is_file():
        return [str(pythonw), "-m", "sugarscraper.gui"]
    return [str(executable), "-m", "sugarscraper.gui"]


def _helper_python() -> str:
    """Prefer pythonw.exe so the detached helper never flashes a console."""
    executable = Path(sys.executable)
    pythonw = executable.with_name("pythonw.exe")
    try:
        if pythonw.is_file():
            return str(pythonw)
    except OSError:
        pass
    return str(executable)


def _update_log_path() -> Path:
    return Path(tempfile.gettempdir()) / "sugarScraper-update.log"


def _launch_log(message: str) -> None:
    """Append to a Python-side log that survives even if the helper never starts."""
    try:
        path = Path(tempfile.gettempdir()) / "sugarScraper-update-launch.log"
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")
    except OSError:
        pass


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def launch_installer(installer: Path, *, version: str = "") -> Path:
    """Start a detached Python helper that installs the update and relaunches this app."""
    if sys.platform != "win32":
        raise UpdateError("Automatic updates are only supported on Windows.")
    if not installer.is_file():
        raise UpdateError(f"Installer not found: {installer}")

    command = app_launch_command()
    app_cmd = json.dumps(command)
    app_python = str(Path(sys.executable))
    helper_python = _helper_python()

    _launch_log(
        "launch "
        f"installer={installer} size={_file_size(installer)} version={version!r} "
        f"app_cmd={app_cmd} app_python={app_python} pid={os.getpid()}"
    )

    flags = getattr(subprocess, "DETACHED_PROCESS", 0)
    flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        process = subprocess.Popen(
            [
                helper_python,
                "-m",
                "sugarscraper.update_helper",
                "--installer",
                str(installer),
                "--app-cmd",
                app_cmd,
                "--app-python",
                app_python,
                "--app-version",
                version,
                "--app-pid",
                str(os.getpid()),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
    except OSError as exc:
        _launch_log(f"helper_launch_failed={exc}")
        raise UpdateError(f"Could not start the installer: {exc}") from exc
    _launch_log(f"helper_started pid={process.pid} python={helper_python}")
    return _update_log_path()
