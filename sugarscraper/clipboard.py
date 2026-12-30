"""Put downloaded files on the system clipboard as copied files.

A copied file on every desktop is a reference to its path, so the file has to
stay on disk until it has been pasted. Copies live in a cache folder inside the
OS temp directory and are cleaned up on later copies / stale launches.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

STALE_SECONDS = 24 * 60 * 60
CACHE_NAME = "sugar-scraper-clipboard"


class ClipboardError(RuntimeError):
    """Files could not be placed on the system clipboard."""


def cache_dir() -> Path:
    directory = Path(tempfile.gettempdir()) / CACHE_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def new_slot() -> Path:
    """Create a fresh temp folder for one clipboard copy."""
    return Path(tempfile.mkdtemp(prefix="copy-", dir=cache_dir()))


def cleanup_stale(max_age: float = STALE_SECONDS) -> None:
    """Remove clipboard folders left behind by earlier sessions."""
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


def set_files(paths: list[Path]) -> None:
    """Put existing files on the clipboard as a file copy."""
    files = [Path(path).resolve() for path in paths]
    if not files:
        raise ClipboardError("There is nothing to copy.")
    missing = [path for path in files if not path.is_file()]
    if missing:
        raise ClipboardError(f"File is missing: {missing[0]}")

    if sys.platform == "win32":
        _set_windows_files(files)
    elif sys.platform == "darwin":
        _set_macos_files(files)
    else:
        _set_linux_files(files)


def _windows_hdrop_bytes(files: list[Path]) -> bytes:
    """Build a DROPFILES header followed by a UTF-16LE double-null file list."""
    payload = ("\0".join(str(path) for path in files) + "\0\0").encode("utf-16-le")
    header = struct.pack(
        "<IiiII",
        20,   # pFiles: byte offset from the start of DROPFILES to the file list
        0,    # pt.x
        0,    # pt.y
        0,    # fNC (not a non-client-area drop)
        1,    # fWide: the file names are UTF-16LE
    )
    return header + payload


def clipboard_holds_any(paths: list[Path]) -> bool | None:
    """Return True if the clipboard still references one of these files.

    Returns False when the clipboard holds something else, and None when the
    current clipboard contents cannot be inspected safely.
    """
    files = [Path(path).resolve() for path in paths]
    if not files:
        return False
    try:
        if sys.platform == "win32":
            current = _windows_clipboard_files()
        elif sys.platform == "darwin":
            return _macos_holds_files()
        else:
            current = _linux_clipboard_files()
    except Exception:
        return None
    if current is None:
        return None
    if not current:
        return False
    targets = {_norm(path) for path in files}
    return any(_norm(path) in targets for path in current)


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _windows_clipboard_files() -> list[Path] | None:
    import ctypes
    from ctypes import wintypes

    cf_hdrop = 15
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    shell32.DragQueryFileW.argtypes = [
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.c_void_p,
        wintypes.UINT,
    ]
    shell32.DragQueryFileW.restype = wintypes.UINT

    opened = False
    for _ in range(20):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        return None
    try:
        if not user32.IsClipboardFormatAvailable(cf_hdrop):
            return []
        raw = user32.GetClipboardData(cf_hdrop)
        if not raw:
            return None
        hdrop = ctypes.c_void_p(raw)
        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
        paths: list[Path] = []
        for index in range(count):
            length = shell32.DragQueryFileW(hdrop, index, None, 0)
            if not length:
                continue
            buffer = ctypes.create_unicode_buffer(length + 1)
            shell32.DragQueryFileW(
                hdrop,
                index,
                ctypes.cast(buffer, ctypes.c_void_p),
                length + 1,
            )
            if buffer.value:
                paths.append(Path(buffer.value))
        return paths
    finally:
        user32.CloseClipboard()


def _run_capture(command: list[str], timeout: float = 3.0) -> str | None:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def _linux_clipboard_files() -> list[Path] | None:
    uris: list[str] | None = None
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        types = _run_capture(["wl-paste", "--list-types"])
        if types is not None:
            if "text/uri-list" not in types.splitlines():
                return []
            text = _run_capture(
                ["wl-paste", "--no-newline", "--type", "text/uri-list"]
            )
            uris = text.splitlines() if text is not None else None
    if uris is None and os.environ.get("DISPLAY") and shutil.which("xclip"):
        types = _run_capture(
            ["xclip", "-selection", "clipboard", "-o", "-t", "TARGETS"]
        )
        if types is not None:
            if "text/uri-list" not in types.splitlines():
                return []
            text = _run_capture(
                ["xclip", "-selection", "clipboard", "-o", "-t", "text/uri-list"]
            )
            uris = text.splitlines() if text is not None else None
    if uris is None:
        return None
    paths: list[Path] = []
    for uri in uris:
        uri = uri.strip()
        if not uri or uri.startswith("#"):
            continue
        if uri.startswith("file://"):
            try:
                paths.append(Path(urllib.parse.unquote(uri[7:])))
            except ValueError:
                continue
    return paths


def _macos_holds_files() -> bool | None:
    result = _run_capture(["osascript", "-e", "clipboard info"])
    if result is None:
        return None
    lowered = result.lower()
    if "furl" not in lowered and "file" not in lowered:
        return False
    return None


def _set_windows_files(files: list[Path]) -> None:
    import ctypes
    from ctypes import wintypes

    gmem_moveable = 0x0002
    cf_hdrop = 15
    data = _windows_hdrop_bytes(files)

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    handle = kernel32.GlobalAlloc(gmem_moveable, len(data))
    if not handle:
        raise ClipboardError("Could not allocate clipboard memory.")
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        kernel32.GlobalFree(handle)
        raise ClipboardError("Could not lock clipboard memory.")
    try:
        ctypes.memmove(pointer, data, len(data))
    finally:
        kernel32.GlobalUnlock(handle)

    opened = False
    for _ in range(20):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        kernel32.GlobalFree(handle)
        raise ClipboardError("The clipboard is busy. Try again.")
    try:
        if not user32.EmptyClipboard():
            kernel32.GlobalFree(handle)
            raise ClipboardError("Could not clear the clipboard.")
        if not user32.SetClipboardData(cf_hdrop, handle):
            kernel32.GlobalFree(handle)
            raise ClipboardError("Could not set the clipboard data.")
        handle = None  # owned by the clipboard now
    finally:
        user32.CloseClipboard()


def _set_macos_files(files: list[Path]) -> None:
    quoted = ", ".join(
        'POSIX file "' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'
        for path in files
    )
    if len(files) == 1:
        value = quoted
    else:
        value = "{" + quoted + "}"
    script = f'set the clipboard to {value}'
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ClipboardError(f"Could not use osascript: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ClipboardError(detail or "Could not set the clipboard.")


def _set_linux_files(files: list[Path]) -> None:
    payload = "\n".join(path.as_uri() for path in files) + "\n"
    commands: list[list[str]] = []
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        commands.append(["wl-copy", "--type", "text/uri-list"])
    if os.environ.get("DISPLAY") and shutil.which("xclip"):
        commands.append(
            ["xclip", "-selection", "clipboard", "-t", "text/uri-list", "-i"]
        )
    if not commands:
        raise ClipboardError(
            "Copying files needs wl-copy (Wayland) or xclip (X11) on Linux."
        )
    errors: list[str] = []
    for command in commands:
        try:
            _run_linux_helper(command, payload)
            return
        except ClipboardError as exc:
            errors.append(str(exc))
    raise ClipboardError(errors[-1] if errors else "Could not set the clipboard.")


def _run_linux_helper(command: list[str], payload: str) -> None:
    try:
        with tempfile.TemporaryFile() as err:
            result = subprocess.run(
                command,
                input=payload,
                text=True,
                timeout=10,
                stdout=subprocess.DEVNULL,
                stderr=err,
            )
            err.seek(0)
            detail = err.read().decode("utf-8", "replace").strip()
    except subprocess.TimeoutExpired as exc:
        raise ClipboardError(
            "Clipboard helper timed out (wl-copy/xclip should fork into the "
            "background; try again)."
        ) from exc
    except OSError as exc:
        raise ClipboardError(f"Clipboard helper failed: {exc}") from exc
    if result.returncode != 0:
        raise ClipboardError(detail or "Could not set the clipboard.")
