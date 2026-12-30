"""Temporary preview videos and ffmpeg frame streaming.

Preview playback downloads a reel into the OS temp directory, plays frames
decoded by ffmpeg, and removes the temp file when the selection changes or the
app closes. Nothing is written to the user's downloads folder.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

STALE_SECONDS = 24 * 60 * 60
CACHE_NAME = "sugar-scraper-preview"
FPS = 15
DURATION_RE = re.compile(
    r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)"
)


def cache_dir() -> Path:
    directory = Path(tempfile.gettempdir()) / CACHE_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def new_slot() -> Path:
    """Create a fresh temp folder for one preview playback."""
    return Path(tempfile.mkdtemp(prefix="view-", dir=cache_dir()))


def cleanup_stale(max_age: float = STALE_SECONDS) -> None:
    """Remove preview folders left behind by earlier sessions."""
    try:
        root = cache_dir()
    except OSError:
        return
    now = time.time()
    for entry in root.iterdir():
        try:
            if now - entry.stat().st_mtime <= max_age:
                continue
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
        except OSError:
            continue


def ffmpeg_executable() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        found = shutil.which("ffmpeg")
        if found:
            return found
        raise RuntimeError("ffmpeg is not available for video previews.")


def extract_frame(video: Path, target: Path, *, max_size: int = 400) -> bool:
    """Write one small JPEG frame from a downloaded video as a tile cover."""
    try:
        exe = ffmpeg_executable()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.stem + ".tmp" + target.suffix)
        for seek in ("0.2", None):
            command = [exe, "-v", "error", "-y"]
            if seek is not None:
                command.extend(["-ss", seek])
            command.extend(
                [
                    "-i",
                    str(video),
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale={max_size}:-2",
                    "-q:v",
                    "4",
                    str(temporary),
                ]
            )
            try:
                result = subprocess.run(
                    command, capture_output=True, timeout=20
                )
            except Exception:
                continue
            if (
                result.returncode == 0
                and temporary.is_file()
                and temporary.stat().st_size > 0
            ):
                os.replace(temporary, target)
                return True
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    except Exception:
        return False


def probe_duration(path: Path, ffmpeg: str | None = None) -> float:
    """Ask ffmpeg for the video duration in seconds (0.0 when unknown)."""
    try:
        exe = ffmpeg or ffmpeg_executable()
        result = subprocess.run(
            [exe, "-hide_banner", "-nostdin", "-i", str(path)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        text = (result.stderr or "") + (result.stdout or "")
        match = DURATION_RE.search(text)
        if not match:
            return 0.0
        hours = int(match.group(1))
        minutes = int(match.group(2))
        seconds = float(match.group(3))
        return hours * 3600 + minutes * 60 + seconds
    except Exception:
        return 0.0


def frame_command(
    ffmpeg: str,
    path: Path,
    width: int,
    height: int,
    *,
    fps: int = FPS,
    background: str = "0x161A24",
    start: float = 0.0,
) -> list[str]:
    """Build an ffmpeg command that streams fixed-size RGB frames to stdout."""
    filters = (
        f"fps={fps},"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={background}"
    )
    command = [ffmpeg, "-v", "error", "-nostdin"]
    if start > 0.001:
        command.extend(["-ss", f"{start:.3f}"])
    command.extend(
        [
            "-i",
            str(path),
            "-an",
            "-sn",
            "-vf",
            filters,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
    )
    return command
