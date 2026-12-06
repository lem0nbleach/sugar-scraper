"""Download a reel's video/audio with yt-dlp, or a post's photos from its page data."""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

MAX_IMAGE_BYTES = 24 * 1024 * 1024
MAX_VIDEO_BYTES = 512 * 1024 * 1024

#: Highest quality first: the separate video and audio streams, then the merged
#: ``bestvideo`` (which still prefers the largest frame), then the plain best
#: progressive file.  ``"mp4"`` alone would grab a pre-merged 720p HLS stream
#: even when a 1080p DASH variant exists, which is what this used to do.
VIDEO_FORMAT = "bestvideo+bestaudio/bestvideo*+bestaudio/best"
AUDIO_FORMAT = "bestaudio/best"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)
_MEDIA_HOSTS = ("instagram.com", "cdninstagram.com", "fbcdn.net")


def _allowed_media_host(url: str) -> bool:
    """True only for Instagram's own page and media hosts.

    The cookie jar belongs to instagram.com. Attaching it to whatever host the
    page JSON happens to mention would hand the session to a third party, so the
    fetch helpers only send Cookie for these hosts.
    """
    parsed = urlparse(url or "")
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == name or host.endswith("." + name) for name in _MEDIA_HOSTS)


_SHORTCODE = re.compile(r"instagram\.com/(?:[^/?#]+/)?(?:p|reel|tv)/([A-Za-z0-9_-]+)")
_CANDIDATE_BLOCK = re.compile(
    r'"image_versions2"\s*:\s*\{\s*"candidates"\s*:\s*\[(.*?)\]',
    re.DOTALL,
)
_CANDIDATE = re.compile(
    r'"width"\s*:\s*(\d+)\s*,\s*"height"\s*:\s*\d+\s*,\s*"url"\s*:\s*"([^"]+)"'
)
_DISPLAY_URL = re.compile(r'"display_url"\s*:\s*"([^"]+)"')
_OG_IMAGE = re.compile(
    r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_VIDEO_URL = re.compile(r'"video_url"\s*:\s*"([^"]+)"')
_VIDEO_BLOCK = re.compile(r'"video_versions"\s*:\s*\[(.*?)\]', re.DOTALL)
_VIDEO_CANDIDATE = re.compile(
    r'"width"\s*:\s*(\d+)[^{}]*?"url"\s*:\s*"([^"]+)"', re.DOTALL
)
_OG_VIDEO = re.compile(
    r'<meta[^>]+property=["\']og:video["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)


class _QuietLogger:
    """yt-dlp prints its own ERROR lines; ours carries the useful detail."""

    def debug(self, message: str) -> None:
        pass

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        pass


class DownloadFailed(RuntimeError):
    pass


def shortcode_from_url(url: str) -> str | None:
    match = _SHORTCODE.search(url or "")
    return match.group(1) if match else None


def download(
    url: str,
    out_dir: Path,
    cookiefile: Path | None = None,
    *,
    audio: bool = False,
    progress: Callable[[float], None] | None = None,
) -> Path:
    """Save one post's video (or its audio) and return the file.

    yt-dlp does most of the work, but Instagram sometimes answers it with an
    empty body ("Failed to parse JSON"). The post page itself still carries the
    media URL, so that is the fallback.
    """
    attempts = 3
    for attempt in range(1, attempts + 1):
        try:
            return _download_with_ytdlp(
                url, out_dir, cookiefile, audio=audio, progress=progress
            )
        except DownloadFailed as first:
            try:
                return _download_from_page(
                    url, out_dir, cookiefile, audio=audio, progress=progress
                )
            except DownloadFailed as second:
                reason = f"{first} | page fallback: {second}"
                if attempt == attempts:
                    raise DownloadFailed(reason) from second
                # Instagram's throttling ("feedback_required", empty bodies) is
                # usually gone after a short pause, so retry twice before giving up.
                time.sleep(2 if attempt == 1 else 6)
    raise AssertionError("unreachable")


def _download_from_page(
    url: str,
    out_dir: Path,
    cookiefile: Path | None,
    *,
    audio: bool,
    progress: Callable[[float], None] | None,
) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    shortcode = shortcode_from_url(url) or "reel"
    cookie_header = _cookie_header(cookiefile)
    page = _fetch_page(url, cookie_header)
    media_url = _video_from_page(page)
    if not media_url:
        media_url = rendered_media(url).get("video")
    suffix = Path(urlparse(media_url).path).suffix.lower() or ".mp4"
    video_path = out_dir / f"{shortcode}{suffix}"
    _fetch_stream(media_url, video_path, cookie_header, progress)
    if not audio:
        return video_path
    return _extract_audio(video_path, out_dir / f"{shortcode}.mp3")


def _video_from_page(page: str) -> str | None:
    if not page:
        return None
    page = page.replace("\\/", "/").replace("\\u0026", "&")
    direct = _VIDEO_URL.search(page)
    if direct and direct.group(1).startswith("https://"):
        return direct.group(1)
    candidates = [
        (int(width), video_url)
        for width, video_url in _VIDEO_CANDIDATE.findall(
            "".join(block.group(1) for block in _VIDEO_BLOCK.finditer(page))
        )
        if video_url.startswith("https://")
    ]
    if candidates:
        return max(candidates, key=lambda pair: pair[0])[1]
    og_video = _OG_VIDEO.search(page)
    if og_video and og_video.group(1).startswith("https://"):
        return og_video.group(1)
    return None


_JSON_SCRIPT = re.compile(
    r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', re.DOTALL
)


def rendered_media(url: str) -> dict[str, object]:
    """Open a post in a real browser and read the media out of the page's own JSON.

    Instagram stopped shipping the post JSON inside the HTML it returns to plain
    HTTP clients, but the page still renders from a ``PolarisPostRootQuery`` blob
    once the browser runs its JavaScript. That blob is what this reads.
    """
    try:
        from . import browser
    except Exception as exc:  # pragma: no cover - import problems are fatal
        raise DownloadFailed(f"reading the post needs the browser helper: {exc}") from exc

    try:
        with browser.browser_context(
            headless=True, engine="firefox", import_firefox=False
        ) as context:
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(4_000)
            html = page.content()
    except DownloadFailed:
        raise
    except Exception as exc:
        raise DownloadFailed(f"the browser could not open the post: {exc}") from exc

    return media_from_rendered(html, shortcode_from_url(url))


def media_from_rendered(html: str, shortcode: str | None = None) -> dict[str, object]:
    """Pull the video URL and every photo URL out of a rendered post page."""
    if not html:
        return {"video": None, "images": [], "code": None}

    nodes: list[dict[str, object]] = []
    for block in _JSON_SCRIPT.finditer(html):
        text = block.group(1)
        if "video_versions" not in text and "image_versions2" not in text:
            continue
        try:
            data = json.loads(html_lib.unescape(text))
        except (ValueError, TypeError):
            continue
        nodes.extend(_media_nodes(data))

    if not nodes:
        return {"video": None, "images": [], "code": None}

    matching = [node for node in nodes if shortcode and node.get("code") == shortcode]
    pool = matching or nodes

    video = _best_video(pool)
    images = _images_from_nodes(pool if not video else [node for node in pool if node.get("video_versions")])
    if not images:
        images = _images_from_nodes(pool)
    code = None
    for node in pool:
        if isinstance(node.get("code"), str):
            code = node["code"]
            break
    return {"video": video, "images": images, "code": code}


def _media_nodes(node: object) -> list[dict[str, object]]:
    from collections import deque

    found: list[dict[str, object]] = []
    queue = deque([node])
    while queue:
        current = queue.popleft()
        if isinstance(current, dict):
            if "video_versions" in current or "image_versions2" in current:
                found.append(current)
            queue.extend(current.values())
        elif isinstance(current, list):
            queue.extend(current)
    return found


def _best_video(nodes: list[dict[str, object]]) -> str | None:
    best_url: str | None = None
    best_score = (-1, -1.0)
    for node in nodes:
        for version in node.get("video_versions") or []:
            if not isinstance(version, dict):
                continue
            candidate = version.get("url")
            if not isinstance(candidate, str) or not candidate.startswith("http"):
                continue
            area = int(version.get("width") or 0) * int(version.get("height") or 1)
            bitrate = float(version.get("bitrate") or 0.0)
            score = (area, bitrate)
            if score > best_score:
                best_score = score
                best_url = candidate
    return best_url


def _images_from_nodes(nodes: list[dict[str, object]]) -> list[str]:
    urls: list[str] = []
    for node in nodes:
        carousel = node.get("carousel_media") or []
        if isinstance(carousel, list) and carousel:
            for entry in carousel:
                if isinstance(entry, dict):
                    url = _widest_image(entry.get("image_versions2"))
                    if url:
                        urls.append(url)
            continue
        url = _widest_image(node.get("image_versions2"))
        if url:
            urls.append(url)
    return _unique(urls)


def _widest_image(block: object) -> str | None:
    """Pick the largest candidate; Instagram's URLs are signed, so leave them alone."""
    if not isinstance(block, dict):
        return None
    best_url: str | None = None
    best_area = -1
    for candidate in block.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        url = candidate.get("url")
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        area = int(candidate.get("width") or 0) * int(candidate.get("height") or 1)
        if area > best_area:
            best_area = area
            best_url = url
    return best_url


def _fetch_stream(
    url: str,
    target: Path,
    cookie_header: str | None,
    progress: Callable[[float], None] | None,
) -> Path:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Referer": "https://www.instagram.com/",
    }
    if cookie_header and _allowed_media_host(url):
        headers["Cookie"] = cookie_header
    request = urllib.request.Request(url, headers=headers)
    tmp = target.with_name(target.name + ".part")
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            with tmp.open("wb") as handle:
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > MAX_VIDEO_BYTES:
                        raise DownloadFailed("the video is larger than 512 MB")
                    handle.write(chunk)
                    if progress is not None and total:
                        progress(min(100.0, done * 100.0 / total))
    except (urllib.error.URLError, OSError) as exc:
        tmp.unlink(missing_ok=True)
        raise DownloadFailed(f"Could not download {url}: {exc}") from exc
    except DownloadFailed:
        tmp.unlink(missing_ok=True)
        raise
    if not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise DownloadFailed("Instagram returned an empty video.")
    tmp.replace(target)
    if progress is not None:
        progress(100.0)
    return target


def _extract_audio(source: Path, target: Path) -> Path:
    try:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - depends on the machine
        raise DownloadFailed(f"turning the video into mp3 needs ffmpeg: {exc}") from exc
    result = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-i",
            str(source),
            "-vn",
            "-acodec",
            "libmp3lame",
            "-b:a",
            "192k",
            str(target),
        ],
        capture_output=True,
    )
    if result.returncode != 0 or not target.exists():
        raise DownloadFailed("ffmpeg could not turn the video into mp3.")
    source.unlink(missing_ok=True)
    return target


def _download_with_ytdlp(
    url: str,
    out_dir: Path,
    cookiefile: Path | None = None,
    *,
    audio: bool = False,
    progress: Callable[[float], None] | None = None,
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
        "noprogress": True,
        "logger": _QuietLogger(),
    }
    if audio:
        options["format"] = AUDIO_FORMAT
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
    else:
        options["format"] = VIDEO_FORMAT
        options["merge_output_format"] = "mp4"
    try:
        import imageio_ffmpeg

        options["ffmpeg_location"] = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass

    if cookiefile is not None and Path(cookiefile).exists():
        options["cookiefile"] = str(cookiefile)

    if progress is not None:

        def _hook(data: dict) -> None:
            try:
                if data.get("status") == "finished":
                    progress(100.0)
                    return
                total = data.get("total_bytes") or data.get("total_bytes_estimate")
                if total:
                    done = data.get("downloaded_bytes") or 0
                    progress(min(100.0, done * 100.0 / total))
            except Exception:
                pass

        options["progress_hooks"] = [_hook]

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


def download_images(
    url: str,
    out_dir: Path,
    cookiefile: Path | None = None,
    *,
    progress: Callable[[float], None] | None = None,
) -> list[Path]:
    """Save every photo of a post (all carousel slides) and return the saved paths.

    yt-dlp knows how to unpack carousel posts while it has a session; when Instagram
    hides the photos from it (image-only posts have no video formats), the same URLs
    are read from the post page's embedded JSON instead.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    shortcode = shortcode_from_url(url) or "post"
    cookie_header = _cookie_header(cookiefile)

    image_urls: list[str] = []
    for attempt in range(2):
        image_urls = _unique(_collect_image_urls(url, cookiefile, cookie_header))
        if image_urls:
            break
        if attempt == 0:
            time.sleep(3)
    if not image_urls:
        raise DownloadFailed(
            "No photos found in this post. Private posts need a fresh `sugar login`."
        )

    saved: list[Path] = []
    seen: set[str] = set()
    for image_url in image_urls:
        data, content_type = _fetch_image(image_url, cookie_header)
        digest = hashlib.sha1(data).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        suffix = _image_suffix(image_url, content_type)
        name = (
            f"{shortcode}{suffix}"
            if len(image_urls) == 1
            else f"{shortcode}_{len(saved) + 1:02d}{suffix}"
        )
        target = out_dir / name
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(target)
        saved.append(target)
        if progress is not None:
            progress(100.0 * len(saved) / max(1, len(image_urls)))

    if not saved:
        raise DownloadFailed("Instagram returned only duplicate or empty images.")
    return saved


def _collect_image_urls(
    url: str,
    cookiefile: Path | None,
    cookie_header: str | None,
) -> list[str]:
    problems: list[str] = []
    for collector in (_images_from_rendered, _images_from_ytdlp, _images_from_page):
        try:
            found = collector(url, cookiefile, cookie_header)
        except DownloadFailed as exc:
            problems.append(str(exc))
            continue
        if found:
            return found
    detail = f" ({problems[-1]})" if problems else ""
    raise DownloadFailed(f"Instagram did not return any photo for this post{detail}")


def _images_from_ytdlp(
    url: str,
    cookiefile: Path | None,
    _cookie_header: str | None,
) -> list[str]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise DownloadFailed("yt-dlp is not installed. Run: pip install yt-dlp") from exc

    options: dict[str, object] = {
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _QuietLogger(),
        "socket_timeout": 20,
    }
    if cookiefile is not None and Path(cookiefile).exists():
        options["cookiefile"] = str(cookiefile)

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False, process=False)
    except Exception as exc:
        raise DownloadFailed(f"yt-dlp could not read this post: {exc}") from exc
    return _images_from_info(info)


def _images_from_info(info: object) -> list[str]:
    if not isinstance(info, dict):
        return []
    entries = info.get("entries") or [info]
    urls: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        thumbnails = [item for item in entry.get("thumbnails") or [] if isinstance(item, dict)]
        best = max(
            thumbnails,
            key=lambda item: (item.get("width") or 0) * (item.get("height") or 0),
            default=None,
        )
        candidate = best.get("url") if best else entry.get("thumbnail")
        if _is_photo_url(candidate):
            urls.append(str(candidate))
    return urls


def _images_from_rendered(
    url: str,
    _cookiefile: Path | None,
    _cookie_header: str | None,
) -> list[str]:
    found = rendered_media(url).get("images") or []
    if not found:
        raise DownloadFailed("the rendered page did not include any photo")
    return [str(item) for item in found]


def _images_from_page(
    url: str,
    _cookiefile: Path | None,
    cookie_header: str | None,
) -> list[str]:
    page = _fetch_page(url, cookie_header)
    urls = _scan_page_images(page)
    if not urls:
        raise DownloadFailed("The post page did not include any photo.")
    return urls


def _scan_page_images(page: str) -> list[str]:
    if not page:
        return []
    # Instagram escapes slashes inside its embedded JSON.
    page = page.replace("\\/", "/").replace("\\u0026", "&")

    urls: list[str] = []
    for block in _CANDIDATE_BLOCK.finditer(page):
        candidates = [
            (int(width), image_url)
            for width, image_url in _CANDIDATE.findall(block.group(1))
            if _is_photo_url(image_url)
        ]
        if candidates:
            urls.append(max(candidates, key=lambda pair: pair[0])[1])
    if urls:
        return urls

    urls = [item for item in _DISPLAY_URL.findall(page) if _is_photo_url(item)]
    if urls:
        return urls

    og_image = _OG_IMAGE.search(page)
    if og_image and _is_photo_url(og_image.group(1)):
        return [og_image.group(1)]
    return []


def _is_photo_url(url: object) -> bool:
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    path = urlparse(url).path.lower()
    if "/t51.2885-19/" in path:  # profile pictures
        return False
    return path.endswith(tuple(IMAGE_SUFFIXES))


def _unique(urls: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for url in urls:
        key = urlparse(url).path.rsplit("/", 1)[-1]
        if key in seen:
            continue
        seen.add(key)
        ordered.append(url)
    return ordered


def _fetch_page(url: str, cookie_header: str | None) -> str:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.instagram.com/",
    }
    if cookie_header and _allowed_media_host(url):
        headers["Cookie"] = cookie_header
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read(MAX_IMAGE_BYTES * 4).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        raise DownloadFailed(f"Could not open {url}: {exc}") from exc


def _fetch_image(url: str, cookie_header: str | None) -> tuple[bytes, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Referer": "https://www.instagram.com/",
    }
    if cookie_header and _allowed_media_host(url):
        headers["Cookie"] = cookie_header
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read(MAX_IMAGE_BYTES + 1)
            content_type = response.headers.get("Content-Type", "")
    except (urllib.error.URLError, OSError) as exc:
        raise DownloadFailed(f"Could not download {url}: {exc}") from exc
    if not data:
        raise DownloadFailed("Instagram returned an empty image.")
    if len(data) > MAX_IMAGE_BYTES:
        raise DownloadFailed("Instagram returned an unexpectedly large image.")
    return data, content_type


def _image_suffix(url: str, content_type: str) -> str:
    kind = (content_type or "").split(";")[0].strip().lower()
    known = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
    if kind in known:
        return known[kind]
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return ".jpg" if suffix == ".jpeg" else suffix
    return ".jpg"


def _cookie_header(cookiefile: Path | None) -> str | None:
    """Turn the exported Netscape cookie jar into a Cookie request header."""
    if cookiefile is None:
        return None
    path = Path(cookiefile)
    if not path.exists():
        return None
    parts: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) < 7:
            continue
        domain, _, _, _, _, name, value = fields[:7]
        if "instagram.com" not in domain or not name:
            continue
        parts.append(f"{name}={value}")
    return "; ".join(parts) or None
