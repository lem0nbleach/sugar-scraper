"""  """"""Playwright helpers: persistent profiles, Firefox cookie import, cookie export."""

from __future__ import annotations

import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from playwright.sync_api import BrowserContext, Page, sync_playwright

from . import firefox

APP_DIR = Path(os.environ.get("SUGARSCRAPER_HOME", Path.home() / ".sugar-scraper"))
PROFILES_DIR = APP_DIR / "profiles"
COOKIE_FILE = APP_DIR / "cookies.txt"
DATA_DIR = APP_DIR / "data"
THUMBNAIL_DIR = APP_DIR / "thumbnails"
DOWNLOAD_DIR = Path(os.environ.get("SUGARSCRAPER_DOWNLOADS", Path.cwd() / "downloads"))

_SAFE_DIR = re.compile(r"[^a-z0-9._-]+")


def account_slug(username: str) -> str:
    cleaned = _SAFE_DIR.sub("_", (username or "").strip().lower()).strip("_")
    return cleaned or "account"


def account_download_root(username: str) -> Path:
    """Per-account folder under the downloads root."""
    return DOWNLOAD_DIR / account_slug(username)


def account_download_dir(
    username: str, *, audio: bool = False, images: bool = False
) -> Path:
    """Video goes to <user>/video, audio to <user>/audio, photos to <user>/images."""
    folder = "images" if images else ("audio" if audio else "video")
    return account_download_root(username) / folder

_VIEWPORT = {"width": 1280, "height": 900}
_CHROME_ARGS = ["--disable-blink-features=AutomationControlled"]

LAST_IMPORTED_PROFILE: Path | None = None


def ensure_dirs() -> None:
    for directory in (APP_DIR, PROFILES_DIR, DATA_DIR, THUMBNAIL_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def profile_dir(engine: str) -> Path:
    return PROFILES_DIR / engine


def open_page(ctx: BrowserContext) -> Page:
    """Reuse the initial page opened by launch_persistent_context.

    A persistent context starts with one blank page/window. Calling
    ctx.new_page() for the scrape creates a second window in Firefox; navigate
    the existing page instead and close any extra restored pages.
    """
    pages = [page for page in ctx.pages if not page.is_closed()]
    if not pages:
        return ctx.new_page()
    page = pages[0]
    for extra in pages[1:]:
        try:
            extra.close()
        except Exception:
            pass
    return page


@contextmanager
def browser_context(
    *,
    headless: bool,
    engine: str = "firefox",
    import_firefox: bool = True,
) -> Iterator[BrowserContext]:
    """Open a persistent browser profile, importing the real Firefox session.

    Cookies are read from the user's own Firefox profile so their password manager
    and existing Instagram login keep working. The automation browser itself is
    Playwright's Firefox build, which has no extensions.
    """
    global LAST_IMPORTED_PROFILE
    ensure_dirs()
    LAST_IMPORTED_PROFILE = None

    with sync_playwright() as pw:
        ctx = _launch(pw, engine, headless)
        ctx.set_default_timeout(20_000)

        if import_firefox:
            try:
                session = firefox.find_session()
            except Exception:
                session = None
            if session is not None and _add_cookies(ctx, session.cookies):
                LAST_IMPORTED_PROFILE = session.profile

        try:
            yield ctx
        finally:
            try:
                save_cookies(ctx)
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass


def _launch(pw, engine: str, headless: bool) -> BrowserContext:
    user_data_dir = str(profile_dir(engine))
    if engine == "chromium":
        try:
            return pw.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                headless=headless,
                channel="chrome",
                args=_CHROME_ARGS,
                viewport=_VIEWPORT,
            )
        except Exception:
            return pw.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                headless=headless,
                args=_CHROME_ARGS,
                viewport=_VIEWPORT,
            )

    return pw.firefox.launch_persistent_context(
        user_data_dir=user_data_dir,
        headless=headless,
        viewport=_VIEWPORT,
        firefox_user_prefs={"dom.webdriver.enabled": False},
    )


def _add_cookies(ctx: BrowserContext, cookies: list[dict[str, Any]]) -> int:
    added = 0
    for cookie in cookies:
        try:
            ctx.add_cookies([cookie])
            added += 1
        except Exception:
            continue
    return added


def has_session(ctx: BrowserContext) -> bool:
    now = time.time()
    for cookie in ctx.cookies("https://www.instagram.com"):
        if cookie.get("name") != "sessionid" or not cookie.get("value"):
            continue
        expires = cookie.get("expires", -1)
        if expires in (-1, None) or expires > now:
            return True
    return False


def save_cookies(ctx: BrowserContext) -> Path | None:
    try:
        cookies = ctx.cookies()
    except Exception:
        return None
    return write_netscape(cookies)


def write_netscape(cookies: list[dict[str, Any]], path: Path = COOKIE_FILE) -> Path | None:
    """Write Instagram cookies in Netscape format for yt-dlp / curl."""
    lines = ["# Netscape HTTP Cookie File", "# Generated by Sugar Scraper", ""]
    for cookie in cookies:
        domain = cookie.get("domain", "")
        if "instagram.com" not in domain:
            continue
        expires = int(cookie.get("expires") or 0)
        if expires < 0:
            expires = 0
        lines.append(
            "\t".join(
                [
                    domain,
                    "TRUE" if domain.startswith(".") else "FALSE",
                    cookie.get("path") or "/",
                    "TRUE" if cookie.get("secure") else "FALSE",
                    str(expires),
                    cookie.get("name", ""),
                    cookie.get("value", ""),
                ]
            )
        )

    if len(lines) <= 3:
        return None

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
