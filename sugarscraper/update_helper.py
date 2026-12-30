"""Detached updater helper.

Launched by :func:`sugarscraper.updater.launch_installer` with the venv's
``pythonw.exe``. It waits for the GUI to exit, runs the downloaded installer
silently, re-runs the environment setup if the version did not change, verifies
the result, and relaunches the app.

Only the standard library is used, so an agent that replaces the ``sugarscraper``
package mid-upgrade cannot break this process.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "sugarScraper-update.log"
INSTALLER_ARGS = [
    "/VERYSILENT",
    "/NORESTART",
    "/SUPPRESSMSGBOXES",
    "/CLOSEAPPLICATIONS",
    "/FORCECLOSEAPPLICATIONS",
    "/LOG",
]


def log_path() -> Path:
    return Path(tempfile.gettempdir()) / LOG_NAME


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(message: str) -> None:
    try:
        with log_path().open("a", encoding="utf-8") as handle:
            handle.write(f"{_now()} {message}\n")
    except OSError:
        pass


def _reset_log() -> None:
    try:
        log_path().write_text("", encoding="utf-8")
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        synchronize = 0x00100000
        wait_timeout = 0x00000102
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(synchronize, False, pid)
            if not handle:
                return False
            try:
                return kernel32.WaitForSingleObject(handle, 0) == wait_timeout
            finally:
                kernel32.CloseHandle(handle)
        except (AttributeError, OSError):
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def wait_for_exit(pid: int, timeout: float = 30.0) -> None:
    if pid <= 0:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.25)


def installed_version(python: str, *, timeout: float = 60.0) -> str:
    if not python or not Path(python).is_file():
        return ""
    try:
        result = subprocess.run(
            [python, "-c", "import sugarscraper; print(sugarscraper.__version__)"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (result.stdout or "").strip()


def app_dir_for(app_cmd: list[str], app_python: str) -> Path | None:
    for candidate in (app_cmd[0] if app_cmd else "", app_python):
        if not candidate:
            continue
        try:
            return Path(candidate).resolve().parents[2]
        except (IndexError, OSError):
            continue
    return None


def powershell_exe() -> str:
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    candidate = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        if candidate.is_file():
            return str(candidate)
    except OSError:
        pass
    return "powershell.exe"


def run_installer(installer: Path) -> int:
    try:
        result = subprocess.run(
            [str(installer), *INSTALLER_ARGS],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as exc:
        log(f"installer launch failed: {exc}")
        return 1
    return result.returncode


def run_setup(setup: Path, app_dir: Path, version: str) -> int:
    try:
        result = subprocess.run(
            [
                powershell_exe(),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(setup),
                "-AppDir",
                str(app_dir),
                "-AppVersion",
                version,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as exc:
        log(f"setup-env launch failed: {exc}")
        return 1
    return result.returncode


def relaunch(command: list[str]) -> None:
    if not command:
        return
    executable = command[0]
    if not Path(executable).is_file():
        log(f"relaunch skipped; missing {executable}")
        return
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        log(f"relaunched {command}")
    except OSError as exc:
        log(f"relaunch failed: {exc}")


def show_message(text: str, title: str, *, flags: int) -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    except (AttributeError, OSError):
        pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="sugarscraper.update_helper")
    parser.add_argument("--installer", required=True)
    parser.add_argument("--app-cmd", default="[]", help="JSON list of the relaunch command")
    parser.add_argument("--app-python", default="")
    parser.add_argument("--app-version", default="")
    parser.add_argument("--app-pid", type=int, default=0)
    return parser.parse_args(argv)


def _app_command(raw: str) -> list[str]:
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    return []


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _reset_log()

    installer = Path(args.installer)
    app_cmd = _app_command(args.app_cmd)
    log(f"Update helper started {_now()}")
    log(f"Installer: {installer} exists={installer.is_file()} size={_size(installer)}")
    log(f"App command: {app_cmd}")
    log(f"App python: {args.app_python} version={args.app_version!r} pid={args.app_pid}")

    exit_code = 1
    try:
        wait_for_exit(args.app_pid, 30.0)
        log("App process exited (or timed out waiting)")
        time.sleep(1.5)

        app_dir = app_dir_for(app_cmd, args.app_python)
        log(f"App dir: {app_dir}")

        exit_code = run_installer(installer)
        log(f"Installer exit code: {exit_code}")

        installed = installed_version(args.app_python)
        log(f"Installed version after installer: {installed!r}")

        if app_dir is not None and args.app_version and installed != args.app_version:
            setup = app_dir / "tools" / "setup-env.ps1"
            if setup.is_file():
                log("Re-running setup-env.ps1 to finish the upgrade...")
                code = run_setup(setup, app_dir, args.app_version)
                log(f"setup-env exit code: {code}")
                installed = installed_version(args.app_python)
                log(f"Installed version after setup-env: {installed!r}")
            else:
                log(f"setup-env.ps1 not found at {setup}")

        if args.app_version and installed != args.app_version:
            log(f"Update verification failed; expected {args.app_version!r}")
            show_message(
                "Sugar Scraper did not finish updating.\n\n"
                f"Expected {args.app_version}, found '{installed or 'nothing'}'.\n\n"
                f"See {log_path()}\nand {app_dir / 'setup.log' if app_dir else 'setup.log'}",
                "Sugar Scraper update",
                flags=0x30,
            )
    except Exception:  # noqa: BLE001 - helper must never die before relaunching
        log("Update helper crashed:\n" + traceback.format_exc())
        show_message(
            f"Sugar Scraper could not run the updater.\n\nSee {log_path()}",
            "Sugar Scraper update",
            flags=0x10,
        )
    finally:
        relaunch(app_cmd)

    return exit_code


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
