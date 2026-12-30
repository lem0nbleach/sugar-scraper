"""Audio playback for the in-app reel preview.

Windows uses the waveOut API directly so volume can be adjusted in software
(per preview, without touching the system volume). Other platforms fall back to
ffplay when it is available.
"""

from __future__ import annotations

import array
import ctypes
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from . import preview_video

SAMPLE_RATE = 44100
CHANNELS = 2
BITS = 16
BLOCK_ALIGN = CHANNELS * BITS // 8
BYTES_PER_SECOND = SAMPLE_RATE * BLOCK_ALIGN

WAVE_MAPPER = 0xFFFFFFFF
WHDR_DONE = 0x00000001


class AudioError(RuntimeError):
    """Audio playback could not be started."""


def available() -> bool:
    if sys.platform == "win32":
        return True
    return shutil.which("ffplay") is not None


def _scale_pcm(data: bytes, volume: float) -> bytes:
    factor = max(0.0, min(1.0, float(volume)))
    if factor >= 0.999:
        return data
    if factor <= 0.001:
        return b"\x00" * len(data)
    samples = array.array("h")
    samples.frombytes(data)
    if sys.byteorder == "big":
        samples.byteswap()
    for index in range(len(samples)):
        samples[index] = int(samples[index] * factor)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


if sys.platform == "win32":

    class _WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ("wFormatTag", ctypes.c_ushort),
            ("nChannels", ctypes.c_ushort),
            ("nSamplesPerSec", ctypes.c_uint32),
            ("nAvgBytesPerSec", ctypes.c_uint32),
            ("nBlockAlign", ctypes.c_ushort),
            ("wBitsPerSample", ctypes.c_ushort),
            ("cbSize", ctypes.c_ushort),
        ]

    class _WAVEHDR(ctypes.Structure):
        pass

    _WAVEHDR._fields_ = [
        ("lpData", ctypes.c_void_p),
        ("dwBufferLength", ctypes.c_uint32),
        ("dwBytesRecorded", ctypes.c_uint32),
        ("dwUser", ctypes.c_void_p),
        ("dwFlags", ctypes.c_uint32),
        ("dwLoops", ctypes.c_uint32),
        ("lpNext", ctypes.POINTER(_WAVEHDR)),
        ("reserved", ctypes.c_void_p),
    ]


class _BasePlayer:
    def start(self) -> None:
        raise NotImplementedError

    def pause(self) -> None:
        raise NotImplementedError

    def resume(self) -> None:
        raise NotImplementedError

    def set_volume(self, volume: float) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError


if sys.platform == "win32":

    class WaveOutPlayer(_BasePlayer):
        """Stream PCM into waveOut with software volume control."""

        BUFFER_SECONDS = 0.06
        BUFFER_COUNT = 6

        def __init__(
            self,
            path: Path,
            *,
            start: float = 0.0,
            volume: float = 0.8,
            on_error: Callable[[str], None] | None = None,
        ) -> None:
            self.path = Path(path)
            self.start_at = max(0.0, float(start))
            self._volume = max(0.0, min(1.0, float(volume)))
            self._on_error = on_error
            self._stop = threading.Event()
            self._paused = False
            self._proc: subprocess.Popen[bytes] | None = None
            self._thread: threading.Thread | None = None
            self._handle: ctypes.c_void_p | None = None
            self._buffers: list[list[object]] = []
            self._headers: list[_WAVEHDR] = []
            self._winmm: ctypes.WinDLL | None = None

        def start(self) -> None:
            winmm = ctypes.WinDLL("winmm", use_last_error=True)
            winmm.waveOutOpen.argtypes = [
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_uint,
                ctypes.POINTER(_WAVEFORMATEX),
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_uint,
            ]
            winmm.waveOutOpen.restype = ctypes.c_uint
            winmm.waveOutPrepareHeader.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(_WAVEHDR),
                ctypes.c_uint,
            ]
            winmm.waveOutPrepareHeader.restype = ctypes.c_uint
            winmm.waveOutUnprepareHeader.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(_WAVEHDR),
                ctypes.c_uint,
            ]
            winmm.waveOutUnprepareHeader.restype = ctypes.c_uint
            winmm.waveOutWrite.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(_WAVEHDR),
                ctypes.c_uint,
            ]
            winmm.waveOutWrite.restype = ctypes.c_uint
            winmm.waveOutPause.argtypes = [ctypes.c_void_p]
            winmm.waveOutPause.restype = ctypes.c_uint
            winmm.waveOutRestart.argtypes = [ctypes.c_void_p]
            winmm.waveOutRestart.restype = ctypes.c_uint
            winmm.waveOutReset.argtypes = [ctypes.c_void_p]
            winmm.waveOutReset.restype = ctypes.c_uint
            winmm.waveOutClose.argtypes = [ctypes.c_void_p]
            winmm.waveOutClose.restype = ctypes.c_uint
            self._winmm = winmm

            fmt = _WAVEFORMATEX(
                wFormatTag=1,  # WAVE_FORMAT_PCM
                nChannels=CHANNELS,
                nSamplesPerSec=SAMPLE_RATE,
                nAvgBytesPerSec=BYTES_PER_SECOND,
                nBlockAlign=BLOCK_ALIGN,
                wBitsPerSample=BITS,
                cbSize=0,
            )
            handle = ctypes.c_void_p()
            result = winmm.waveOutOpen(
                ctypes.byref(handle),
                WAVE_MAPPER,
                ctypes.byref(fmt),
                None,
                None,
                0,
            )
            if result != 0:
                raise AudioError(f"waveOutOpen failed ({result})")
            self._handle = handle

            buffer_size = int(BYTES_PER_SECOND * self.BUFFER_SECONDS)
            buffer_size -= buffer_size % BLOCK_ALIGN
            self._buffers = []
            self._headers = []
            for _ in range(self.BUFFER_COUNT):
                raw = ctypes.create_string_buffer(buffer_size)
                header = _WAVEHDR()
                header.lpData = ctypes.addressof(raw)
                header.dwBufferLength = 0
                header.dwFlags = 0
                prepared = winmm.waveOutPrepareHeader(
                    handle, ctypes.byref(header), ctypes.sizeof(_WAVEHDR)
                )
                if prepared != 0:
                    self._close_device()
                    raise AudioError(f"waveOutPrepareHeader failed ({prepared})")
                self._buffers.append([raw, header, False])
                self._headers.append(header)

            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

        def _close_device(self) -> None:
            handle = self._handle
            self._handle = None
            winmm = self._winmm
            if handle is None or winmm is None:
                return
            try:
                winmm.waveOutReset(handle)
            except Exception:
                pass
            for header in self._headers:
                try:
                    winmm.waveOutUnprepareHeader(
                        handle, ctypes.byref(header), ctypes.sizeof(_WAVEHDR)
                    )
                except Exception:
                    pass
            self._headers = []
            self._buffers = []
            try:
                winmm.waveOutClose(handle)
            except Exception:
                pass

        def _run(self) -> None:
            try:
                exe = preview_video.ffmpeg_executable()
            except Exception as exc:
                self._report(str(exc))
                return
            command = [
                exe,
                "-v",
                "error",
                "-nostdin",
                "-ss",
                f"{self.start_at:.3f}",
                "-i",
                str(self.path),
                "-vn",
                "-f",
                "s16le",
                "-acodec",
                "pcm_s16le",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                str(CHANNELS),
                "pipe:1",
            ]
            try:
                proc = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )
            except OSError as exc:
                self._report(str(exc))
                return
            self._proc = proc
            buffer_size = int(BYTES_PER_SECOND * self.BUFFER_SECONDS)
            buffer_size -= buffer_size % BLOCK_ALIGN
            winmm = self._winmm
            handle = self._handle
            try:
                stream = proc.stdout
                while not self._stop.is_set() and handle is not None and winmm is not None:
                    data = stream.read(buffer_size) if stream is not None else b""
                    if not data:
                        break
                    if len(data) % BLOCK_ALIGN:
                        data = data[: len(data) - len(data) % BLOCK_ALIGN]
                        if not data:
                            continue
                    scaled = _scale_pcm(data, self._volume)
                    slot = self._wait_free_slot()
                    if slot is None:
                        break
                    raw, header, _ = slot  # type: ignore[misc]
                    ctypes.memmove(raw, scaled, len(scaled))
                    header.dwBufferLength = len(scaled)
                    result = winmm.waveOutWrite(
                        handle, ctypes.byref(header), ctypes.sizeof(_WAVEHDR)
                    )
                    if result != 0:
                        break
                    slot[2] = True
                while not self._stop.is_set():
                    self._refresh_slots()
                    if not any(slot[2] for slot in self._buffers):
                        break
                    time.sleep(0.02)
            finally:
                try:
                    if proc.stdout is not None:
                        proc.stdout.close()
                except Exception:
                    pass
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=1)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                self._proc = None

        def _refresh_slots(self) -> None:
            for slot in self._buffers:
                if not slot[2]:
                    continue
                header = slot[1]
                if getattr(header, "dwFlags", 0) & WHDR_DONE:
                    slot[2] = False

        def _wait_free_slot(self) -> list[object] | None:
            while not self._stop.is_set():
                self._refresh_slots()
                for slot in self._buffers:
                    if not slot[2]:
                        return slot
                time.sleep(0.01)
            return None

        def _report(self, message: str) -> None:
            if self._on_error is not None:
                try:
                    self._on_error(message)
                except Exception:
                    pass

        def pause(self) -> None:
            handle = self._handle
            if handle is not None and self._winmm is not None and not self._paused:
                self._paused = True
                self._winmm.waveOutPause(handle)

        def resume(self) -> None:
            handle = self._handle
            if handle is not None and self._winmm is not None and self._paused:
                self._paused = False
                self._winmm.waveOutRestart(handle)

        def set_volume(self, volume: float) -> None:
            self._volume = max(0.0, min(1.0, float(volume)))

        def stop(self) -> None:
            self._stop.set()
            proc = self._proc
            self._proc = None
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            handle = self._handle
            winmm = self._winmm
            if handle is not None and winmm is not None:
                try:
                    winmm.waveOutReset(handle)
                except Exception:
                    pass
            thread = self._thread
            self._thread = None
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=1.0)
            self._close_device()


class FFplayPlayer(_BasePlayer):
    """Fallback audio playback using ffplay with pause/seek process control."""

    def __init__(
        self,
        path: Path,
        *,
        start: float = 0.0,
        volume: float = 0.8,
        position: Callable[[], float] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.path = Path(path)
        self._start_at = max(0.0, float(start))
        self._volume = max(0.0, min(1.0, float(volume)))
        self._position = position
        self._on_error = on_error
        self._proc: subprocess.Popen[bytes] | None = None
        self._paused = False
        self._exe = shutil.which("ffplay")
        if self._exe is None:
            raise AudioError("ffplay is not installed.")

    def _spawn(self) -> None:
        assert self._exe is not None
        command = [
            self._exe,
            "-nodisp",
            "-autoexit",
            "-loglevel",
            "error",
            "-volume",
            str(int(round(max(0.0, min(1.0, self._volume)) * 100))),
            "-ss",
            f"{max(0.0, self._start_at):.3f}",
            str(self.path),
        ]
        try:
            self._proc = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            self._report(str(exc))

    def _report(self, message: str) -> None:
        if self._on_error is not None:
            try:
                self._on_error(message)
            except Exception:
                pass

    def start(self) -> None:
        self._spawn()
        if self._paused and self._proc is not None:
            try:
                os.kill(self._proc.pid, signal.SIGSTOP)
            except OSError:
                pass

    def pause(self) -> None:
        self._paused = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                os.kill(proc.pid, signal.SIGSTOP)
            except OSError:
                pass

    def resume(self) -> None:
        self._paused = False
        proc = self._proc
        if proc is None or proc.poll() is not None:
            self._spawn()
            return
        try:
            os.kill(proc.pid, signal.SIGCONT)
        except OSError:
            pass

    def set_volume(self, volume: float) -> None:
        new = max(0.0, min(1.0, float(volume)))
        if abs(new - self._volume) < 0.005:
            return
        self._volume = new
        if self._position is not None:
            try:
                self._start_at = max(0.0, float(self._position()))
            except Exception:
                pass
        self._stop_proc()
        if not self._paused:
            self._spawn()

    def _stop_proc(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    os.kill(proc.pid, signal.SIGCONT)
                except OSError:
                    pass
                proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=0.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_proc()


def create_player(
    path: Path,
    *,
    start: float = 0.0,
    volume: float = 0.8,
    position: Callable[[], float] | None = None,
    on_error: Callable[[str], None] | None = None,
) -> _BasePlayer | None:
    if sys.platform == "win32":
        player = WaveOutPlayer(
            path, start=start, volume=volume, on_error=on_error
        )
        player.start()
        return player
    if shutil.which("ffplay") is None:
        return None
    player = FFplayPlayer(
        path,
        start=start,
        volume=volume,
        position=position,
        on_error=on_error,
    )
    player.start()
    return player
