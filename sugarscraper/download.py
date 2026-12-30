"""Download a reel via yt-dlp, using the exported Instagram cookies when present."""

from __future__ import annotations

from pathlib import Path


class DownloadFailed(RuntimeError):
    pass


def download(
    url: str,
    out_dir: Path,
    cookiefile: Path | None = None,
    *,
    audio: bool = False,
) -> Path:
    try:
        import yt_dlp
    except ImportError as exc:
        raise DownloadFailed("yt-dlp is not installed. Run: pip install yt-dlp") from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    options: dict[str, object] = {
        "outtmpl": {"default": str(out_dir / "%(id)s.%(ext)s")},
        "noplaylist": True,
        "restrictfilenames": True,
        "overwrites": False,
        "quiet": True,
        "no_warnings": True,
    }
    if audio:
        options["format"] = "bestaudio/best"
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
    else:
        options["format"] = "mp4/bestvideo*+bestaudio/best"
        options["merge_output_format"] = "mp4"
    try:
        import imageio_ffmpeg

        options["ffmpeg_location"] = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass

    if cookiefile is not None and Path(cookiefile).exists():
        options["cookiefile"] = str(cookiefile)

    with yt_dlp.YoutubeDL(options) as ydl:
        try:
            info = ydl.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as exc:
            raise DownloadFailed(str(exc)) from exc

        if not info:
            raise DownloadFailed("yt-dlp returned no metadata for this URL.")

        if audio:
            target = out_dir / f"{info.get('id')}.mp3"
            if target.exists():
                return target

        requested = info.get("requested_downloads") or []
        if requested and requested[0].get("filepath"):
            return Path(requested[0]["filepath"])
        return Path(ydl.prepare_filename(info))
