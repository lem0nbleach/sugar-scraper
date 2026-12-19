"""Collect reel and post shortcodes for a profile, newest first."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from playwright.sync_api import BrowserContext, Page, Response

from . import browser

REEL_HREF_RE = re.compile(r"/reels?/([A-Za-z0-9_-]{5,})")
POST_HREF_RE = re.compile(r"/p/([A-Za-z0-9_-]{5,})")
KIND_REEL = "reel"
KIND_POST = "post"
REEL_PRODUCT_TYPES = frozenset({"clips"})
POST_PRODUCT_TYPES = frozenset({"feed", "carousel_container", "igtv"})
BACKFILL_FILE = "posts-backfill.json"
API_HINTS = ("graphql", "/api/v1/")
TIMESTAMP_KEYS = ("taken_at_timestamp", "taken_at", "date_gmt", "date", "created_at")
THUMBNAIL_KEYS = ("display_url", "thumbnail_src", "thumbnail_url")
MILLISECONDS = 10_000_000_000

SHORTCODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
SHORTCODE_INDEX = {char: index for index, char in enumerate(SHORTCODE_ALPHABET)}
MEDIA_ID_EPOCH_MS = 1_314_220_021_721
MEDIA_ID_SHIFT = 23
PINNED_BUFFER = 6


@dataclass(frozen=True)
class Reel:
    username: str
    shortcode: str
    taken_at: int | None
    estimated: bool = False
    thumbnail_url: str | None = None
    kind: str = KIND_REEL

    @property
    def is_post(self) -> bool:
        return self.kind == KIND_POST

    @property
    def url(self) -> str:
        segment = "p" if self.is_post else "reel"
        return f"https://www.instagram.com/{self.username}/{segment}/{self.shortcode}/"

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "shortcode": self.shortcode,
            "kind": self.kind,
            "url": self.url,
            "taken_at": self.taken_at,
            "posted_at": iso(self.taken_at),
            "estimated": self.estimated,
        }
        if self.thumbnail_url:
            payload["thumbnail_url"] = self.thumbnail_url
        return payload


def kind_from_href(href: str) -> tuple[str, str] | None:
    """Return (kind, shortcode) for a reel or post link."""
    if not href:
        return None
    match = POST_HREF_RE.search(href)
    if match:
        return KIND_POST, match.group(1)
    match = REEL_HREF_RE.search(href)
    if match:
        return KIND_REEL, match.group(1)
    return None


def kind_from_meta(meta: dict[str, Any] | None) -> str | None:
    """Work out whether a node is a reel or a regular post."""
    if not meta:
        return None
    product_type = str(meta.get("product_type") or "")
    if product_type in POST_PRODUCT_TYPES:
        return KIND_POST
    if product_type in REEL_PRODUCT_TYPES:
        return KIND_REEL
    typename = str(meta.get("typename") or "")
    if typename:
        lowered = typename.lower()
        if "video" in lowered:
            return KIND_REEL
        if "image" in lowered or "sidecar" in lowered:
            return KIND_POST
    is_video = meta.get("is_video")
    if is_video is True:
        return KIND_REEL
    if is_video is False:
        return KIND_POST
    return None


def backfill_marker() -> Any:
    return browser.DATA_DIR / BACKFILL_FILE


def posts_backfilled(username: str) -> bool:
    """True once the one-time unbounded pass has run for this account."""
    path = backfill_marker()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    accounts = payload.get("accounts") if isinstance(payload, dict) else None
    return isinstance(accounts, list) and username.lower() in {
        str(name).lower() for name in accounts
    }


def mark_posts_backfilled(username: str) -> None:
    path = backfill_marker()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    accounts = payload.get("accounts")
    if not isinstance(accounts, list):
        accounts = []
    if username.lower() not in {str(name).lower() for name in accounts}:
        accounts.append(username)
    payload["accounts"] = accounts
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def iso(ts: int | None) -> str | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def collect_reels(
    ctx: BrowserContext,
    username: str,
    *,
    max_scrolls: int = 600,
    poll_ms: int = 1500,
    settle: int = 8,
    limit: int | None = None,
    known: set[str] | None = None,
    stop_on_known: bool = False,
    include_posts: bool = False,
    debug: bool = False,
) -> list[Reel]:
    page = browser.open_page(ctx)
    found: dict[str, dict[str, Any]] = {}
    stats: dict[str, Any] = {
        "responses": 0,
        "json": 0,
        "sample_times": None,
    }

    def on_response(response: Response) -> None:
        if "instagram.com" not in response.url:
            return
        api_url = any(hint in response.url for hint in API_HINTS)
        if response.request.resource_type not in ("xhr", "fetch") and not api_url:
            return
        stats["responses"] += 1
        try:
            data = response.json()
        except Exception:
            if debug:
                print(f"  [debug] unreadable response: {response.url[:140]}")
            return
        stats["json"] += 1
        if debug:
            print(f"  [debug] api {response.status} {response.url[:140]}")
        absorb(data, found, stats)

    page.on("response", on_response)
    try:
        start = (
            f"https://www.instagram.com/{username}/"
            if include_posts
            else f"https://www.instagram.com/{username}/reels/"
        )
        page.goto(start, wait_until="domcontentloaded")
        dismiss_overlays(page)
        harvest_embedded(page, found, stats)

        discovered: dict[str, int] = {}
        kinds: dict[str, str] = {}
        scroll_and_collect(
            page,
            discovered,
            kinds=kinds,
            include_posts=include_posts,
            max_scrolls=max_scrolls,
            poll_ms=poll_ms,
            settle=settle,
            stop_at=None if limit is None else limit + PINNED_BUFFER,
            known=known if stop_on_known else None,
            debug=debug,
        )
        harvest_dom(page, discovered, kinds, include_posts)
        harvest_embedded(page, found, stats)

        codes = list(discovered)
        for code, meta in found.items():
            kind = kind_from_meta(meta)
            if code in discovered:
                # the grid tells us what kind a discovered code is
                if kind is not None:
                    kinds.setdefault(code, kind)
                continue
            if (meta.get("owner") or "").lower() != username.lower():
                continue
            # Instagram labels reels as product_type "clips"; anything else
            # is a regular post and only wanted with include_posts.
            if kind is None:
                continue
            if kind == KIND_POST and not include_posts:
                continue
            kinds.setdefault(code, kind)
            codes.append(code)

        if debug:
            dated = sum(1 for meta in found.values() if "taken_at" in meta)
            print(
                f"  [debug] api responses={stats['responses']} parsed={stats['json']} "
                f"unique media={len(found)} with dates={dated}"
            )
            print(f"  [debug] dom shortcodes={len(discovered)} total shortcodes={len(codes)}")
            if stats["sample_times"] is not None:
                print(f"  [debug] sample time fields: {stats['sample_times']}")

        ordered = order_by_date(codes, found)
        reels: list[Reel] = []
        for code in ordered:
            ts = timestamp(found.get(code))
            estimated = False
            if ts is None:
                ts = timestamp_from_shortcode(code)
                estimated = ts is not None
            reels.append(
                Reel(
                    username,
                    code,
                    ts,
                    estimated,
                    thumbnail_from_meta(found.get(code)),
                    kinds.get(code, KIND_REEL),
                )
            )

        if stop_on_known and known:
            reels = [reel for reel in reels if reel.shortcode not in known]

        if limit is not None:
            reels = reels[:limit]

        if debug:
            from_api = sum(1 for reel in reels if reel.taken_at is not None and not reel.estimated)
            estimated_count = sum(1 for reel in reels if reel.estimated)
            print(f"  [debug] dates from api={from_api} estimated={estimated_count}")

        return reels
    finally:
        page.remove_listener("response", on_response)
        try:
            page.close()
        except Exception:
            pass


def absorb(
    data: Any,
    found: dict[str, dict[str, Any]],
    stats: dict[str, Any] | None = None,
) -> None:
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue

        code = node.get("code") or node.get("shortcode")
        ts = None
        for key in TIMESTAMP_KEYS:
            if key in node:
                ts = parse_timestamp(node[key])
                if ts is not None:
                    break

        owner = None
        for key in ("owner", "user"):
            candidate = node.get(key)
            if isinstance(candidate, dict) and isinstance(candidate.get("username"), str):
                owner = candidate["username"]
                break

        product_type = node.get("product_type")
        if not isinstance(product_type, str):
            product_type = None

        if isinstance(code, str) and code:
            meta = found.setdefault(code, {})
            if ts is not None:
                meta.setdefault("taken_at", ts)
            if owner:
                meta.setdefault("owner", owner)
            if product_type:
                meta.setdefault("product_type", product_type)
            is_video = node.get("is_video")
            if isinstance(is_video, bool):
                meta.setdefault("is_video", is_video)
            typename = node.get("__typename") or node.get("typename")
            if isinstance(typename, str):
                meta.setdefault("typename", typename)
            thumb = thumbnail_from_node(node)
            if thumb:
                meta.setdefault("thumbnail_url", thumb)

            if stats is not None and stats.get("sample_times") is None:
                stats["sample_times"] = {
                    key: node[key]
                    for key in node
                    if "time" in key.lower() or "date" in key.lower()
                }

        for value in node.values():
            if isinstance(value, (dict, list)):
                stack.append(value)


def parse_timestamp(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        ts = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        numeric = text.replace(".", "", 1)
        if numeric.isdigit():
            ts = int(float(text))
        else:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
            ts = int(parsed.timestamp())
    else:
        return None

    while ts > MILLISECONDS:
        ts //= 1000
    return ts


def timestamp(meta: dict[str, Any] | None) -> int | None:
    if not meta:
        return None
    value = meta.get("taken_at")
    return int(value) if isinstance(value, (int, float)) else None


def thumbnail_from_meta(meta: dict[str, Any] | None) -> str | None:
    if not meta:
        return None
    value = meta.get("thumbnail_url")
    return value if isinstance(value, str) else None


def thumbnail_from_node(node: dict[str, Any]) -> str | None:
    for key in THUMBNAIL_KEYS:
        value = node.get(key)
        if isinstance(value, str) and value.startswith("https://"):
            return value

    for key in ("image_versions2", "image_versions"):
        versions = node.get(key)
        if not isinstance(versions, dict):
            continue
        url = _candidate_url(versions.get("candidates"), "width")
        if url:
            return url

    url = _candidate_url(node.get("thumbnail_resources"), "config_width")
    return url


def _candidate_url(candidates: Any, width_key: str) -> str | None:
    if not isinstance(candidates, list):
        return None

    usable: list[tuple[int, str]] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        url = candidate.get("url") or candidate.get("src")
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        try:
            width = int(candidate.get(width_key) or 0)
        except (TypeError, ValueError):
            width = 0
        usable.append((width, url))

    if not usable:
        return None
    usable.sort(key=lambda item: item[0] if item[0] > 0 else 10**9)
    for width, url in usable:
        if width >= 320:
            return url
    return usable[-1][1]


def media_id_from_shortcode(code: str) -> int | None:
    value = 0
    for char in code:
        index = SHORTCODE_INDEX.get(char)
        if index is None:
            return None
        value = value * 64 + index
    return value


def timestamp_from_shortcode(code: str) -> int | None:
    """Instagram shortcodes are base64 media IDs; the upper bits are upload time."""
    media_id = media_id_from_shortcode(code)
    if media_id is None:
        return None
    return ((media_id >> MEDIA_ID_SHIFT) + MEDIA_ID_EPOCH_MS) // 1000


def order_by_date(codes: list[str], found: dict[str, dict[str, Any]]) -> list[str]:
    def key(item: tuple[int, str]) -> tuple[int, int, int]:
        index, code = item
        ts = timestamp(found.get(code))
        if ts is None:
            ts = timestamp_from_shortcode(code)
        return (0, -ts, index) if ts is not None else (1, 0, index)

    return [code for _, code in sorted(enumerate(codes), key=key)]


def harvest_embedded(
    page: Page,
    found: dict[str, dict[str, Any]],
    stats: dict[str, Any] | None = None,
) -> None:
    try:
        blobs = page.eval_on_selector_all(
            'script[type="application/json"]',
            "els => els.map(e => e.textContent)",
        )
    except Exception:
        return
    for blob in blobs or []:
        if not blob or len(blob) < 40:
            continue
        try:
            absorb(json.loads(blob), found, stats)
        except Exception:
            continue


def harvest_dom(
    page: Page,
    discovered: dict[str, int],
    kinds: dict[str, str] | None = None,
    include_posts: bool = False,
) -> list[str]:
    added: list[str] = []
    for kind, code in dom_links(page, include_posts):
        if kinds is not None and kind:
            kinds.setdefault(code, kind)
        if code not in discovered:
            discovered[code] = len(discovered)
            added.append(code)
    return added


def dom_links(page: Page, include_posts: bool = False) -> list[tuple[str, str]]:
    selector = 'a[href*="/reel/"]' if not include_posts else 'a[href*="/reel/"], a[href*="/p/"]'
    try:
        hrefs = page.eval_on_selector_all(
            selector,
            "els => els.map(e => e.getAttribute('href'))",
        )
    except Exception:
        return []

    links: list[tuple[str, str]] = []
    seen: set[str] = set()
    for href in hrefs or []:
        found = kind_from_href(href or "")
        if found is None:
            continue
        kind, code = found
        if code in seen:
            continue
        seen.add(code)
        links.append((kind, code))
    return links


def dom_shortcodes(page: Page, include_posts: bool = False) -> list[str]:
    return [code for _, code in dom_links(page, include_posts)]


def dismiss_overlays(page: Page) -> None:
    selectors = (
        'button:has-text("Allow all cookies")',
        'button:has-text("Decline optional cookies")',
        'button:has-text("Not Now")',
        'button:has-text("Not now")',
    )
    for selector in selectors:
        try:
            button = page.query_selector(selector)
            if button is not None and button.is_visible():
                button.click(timeout=2_000)
                page.wait_for_timeout(400)
        except Exception:
            pass
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass


def should_stop_on_known(
    discovered_count: int,
    added: list[str],
    known: set[str] | None,
) -> bool:
    return (
        known is not None
        and discovered_count > PINNED_BUFFER
        and bool(added)
        and added[-1] in known
    )


def scroll_and_collect(
    page: Page,
    discovered: dict[str, int],
    *,
    max_scrolls: int,
    poll_ms: int,
    settle: int,
    stop_at: int | None = None,
    known: set[str] | None = None,
    kinds: dict[str, str] | None = None,
    include_posts: bool = False,
    debug: bool,
) -> None:
    stable = 0
    last_height = -1
    last_count = 0

    for _ in range(max_scrolls):
        added = harvest_dom(page, discovered, kinds, include_posts)
        if should_stop_on_known(len(discovered), added, known):
            break
        try:
            page.evaluate(
                """(selector) => {
                    const links = document.querySelectorAll(selector);
                    const last = links[links.length - 1];
                    if (last) last.scrollIntoView({ block: 'end' });
                    const doc = document.scrollingElement || document.documentElement;
                    window.scrollTo(0, doc.scrollHeight);
                }""",
                "a[href*='/reel/']" if not include_posts else "a[href*='/reel/'], a[href*='/p/']",
            )
            page.wait_for_timeout(poll_ms)
            height = int(
                page.evaluate(
                    "(document.scrollingElement || document.documentElement).scrollHeight"
                )
            )
        except Exception:
            break

        added = harvest_dom(page, discovered)
        count = len(discovered)
        if stop_at is not None and count >= stop_at:
            break
        if should_stop_on_known(count, added, known):
            break
        grew = count > last_count or height != last_height
        if grew:
            stable = 0
            if debug and count != last_count:
                print(f"  [debug] discovered {count} links")
        else:
            stable += 1
            if stable == 3:
                try:
                    page.mouse.wheel(0, 15000)
                    page.wait_for_timeout(poll_ms)
                except Exception:
                    pass
                harvest_dom(page, discovered)
                count = len(discovered)
            if stable >= settle:
                break

        last_height = height
        last_count = count
