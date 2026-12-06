"""Command line interface: sugar login | scrape | sync | run | list | download."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import browser, collect, download as downloader, firefox, remote, store

DEFAULT_USERNAME = "angelina.zhq"
BROWSERS = ("firefox", "chromium")


def add_scrape_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-u", "--username", default=DEFAULT_USERNAME)
    parser.add_argument("--browser", choices=BROWSERS, default="firefox")
    parser.add_argument("--headless", action="store_true", help="Run the browser without a window")
    parser.add_argument(
        "--posts",
        action="store_true",
        help="Also collect regular posts (photo posts and carousels), not only reels",
    )
    parser.add_argument("--max-scrolls", type=int, default=600)
    parser.add_argument("--debug", action="store_true", help="Print API/DOM harvesting details")


def add_count_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-n",
        "--count",
        type=int,
        default=None,
        help="Optional cap on new reels (default: all new until a stored link)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sugar",
        description="Collect Instagram reel links (newest first) and download them.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    login = sub.add_parser("login", help="Reuse the Instagram session from your Firefox profile")
    login.add_argument("--browser", choices=BROWSERS, default="firefox")
    login.add_argument(
        "--force",
        action="store_true",
        help="Open the automation browser instead of importing Firefox cookies",
    )
    login.set_defaults(func=cmd_login)

    scrape = sub.add_parser("scrape", help="Collect every reel link for a profile")
    add_scrape_options(scrape)
    scrape.set_defaults(func=cmd_scrape)

    sync = sub.add_parser(
        "sync",
        help="Login, then scrape new reels until a stored link is reached",
    )
    add_scrape_options(sync)
    add_count_option(sync)
    sync.set_defaults(func=cmd_sync)

    run = sub.add_parser(
        "run",
        help="Login, scrape new reels, then download only those new links",
    )
    add_scrape_options(run)
    add_count_option(run)
    run.add_argument("-o", "--output", default=None, help="Output directory")
    run.set_defaults(func=cmd_run)

    listing = sub.add_parser("list", help="Show the saved links, newest first")
    listing.add_argument("-u", "--username", default=None, help="Account to show (default: last used)")
    listing.add_argument("-n", "--limit", type=int, default=None)
    listing.set_defaults(func=cmd_list)

    fetch = sub.add_parser("download", help="Download one or more saved reels")
    fetch.add_argument(
        "selection",
        nargs="?",
        help="Number (1 = newest), comma list, range (1-5), 'all', or a full reel URL",
    )
    fetch.add_argument("-u", "--username", default=None, help="Account to use (default: last used)")
    fetch.add_argument("-o", "--output", default=None, help="Output directory")
    modes = fetch.add_mutually_exclusive_group()
    modes.add_argument(
        "--video",
        action="store_true",
        help="Download only video (mp4) into the account's video folder; photo posts keep their photos",
    )
    modes.add_argument(
        "--audio",
        action="store_true",
        help="Download only the audio (mp3) into the account's audio folder",
    )
    modes.add_argument(
        "--images",
        action="store_true",
        help="Download only the photos (every carousel slide) into the account's images folder",
    )
    modes.add_argument(
        "--both",
        action="store_true",
        help="Download both: the video of each reel and the photos of each post, in one run",
    )
    fetch.set_defaults(func=cmd_download)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


def cmd_login(args: argparse.Namespace) -> None:
    if not ensure_login(args.browser, force=args.force):
        sys.exit(1)


def cmd_scrape(args: argparse.Namespace) -> None:
    scrape_and_save(args, limit=None, stop_on_known=False)


def cmd_sync(args: argparse.Namespace) -> None:
    if not ensure_login(args.browser):
        sys.exit(1)
    scrape_and_save(args, limit=args.count, stop_on_known=True)


def cmd_run(args: argparse.Namespace) -> None:
    if not ensure_login(args.browser):
        sys.exit(1)

    reels = scrape_and_save(args, limit=args.count, stop_on_known=True)
    pulled_urls = list(getattr(args, "pulled_urls", None) or [])
    urls = [reel.url for reel in reels] + pulled_urls
    if not urls:
        print("No new reels. Nothing to download.")
        return

    out_dir = (
        Path(args.output).expanduser()
        if args.output
        else browser.account_download_dir(args.username)
    )
    cookie = browser.COOKIE_FILE if browser.COOKIE_FILE.exists() else None
    if cookie is None:
        print("No exported cookies found; trying without a session (public reels often work).")

    failures = download_many(urls, out_dir, cookie)
    if failures:
        print(
            f"\n{failures}/{len(urls)} download(s) failed. "
            "Run `sugar login` if Instagram asked for a login."
        )
        sys.exit(1)
    print(f"\nDone. Downloaded {len(urls)} new reel(s) to {out_dir}.")


def ensure_login(engine: str, *, force: bool = False) -> bool:
    browser.ensure_dirs()

    if not force:
        session = firefox.find_session()
        if session is not None:
            path = browser.write_netscape(session.cookies, browser.COOKIE_FILE)
            print("Found an Instagram login in your Firefox profile:")
            print(f"  {session.profile}")
            if path is not None:
                print(f"Exported {len(session.cookies)} Instagram cookies to {path}")
            return True
        print("No Instagram session found in Firefox; opening a login window instead.")

    print(f"Using the {engine} automation profile: {browser.profile_dir(engine)}")
    print("Log in, then return here and press Enter.")
    with browser.browser_context(
        headless=False,
        engine=engine,
        import_firefox=not force,
    ) as ctx:
        page = browser.open_page(ctx)
        page.goto("https://www.instagram.com/accounts/login/", wait_until="domcontentloaded")
        try:
            input("\nPress Enter once you are logged in... ")
        except (EOFError, KeyboardInterrupt):
            print()
        if browser.has_session(ctx):
            print(f"Session saved. Cookies written to {browser.COOKIE_FILE}")
            return True
        print("No Instagram session cookie found. Try again, or log in to Instagram in Firefox.")
        return False


def scrape_and_save(
    args: argparse.Namespace,
    *,
    limit: int | None,
    stop_on_known: bool,
) -> list[collect.Reel]:
    browser.ensure_dirs()
    payload = store.load(args.username)
    pulled_urls: list[str] = []
    if stop_on_known:
        pulled_urls = _pull_shared(args.username, payload)
        if pulled_urls:
            payload = store.load(args.username)
    setattr(args, "pulled_urls", pulled_urls)
    include_posts = bool(getattr(args, "posts", False))
    backfill = include_posts and not collect.posts_backfilled(args.username)
    effective_stop = (stop_on_known or include_posts) and not backfill
    known = store.shortcodes(payload) if effective_stop else set()
    label = "new" if effective_stop else "all"
    kinds = " reels and posts" if include_posts else " reels"
    with browser.browser_context(
        headless=args.headless,
        engine=args.browser,
        import_firefox=True,
    ) as ctx:
        if browser.LAST_IMPORTED_PROFILE is not None:
            print(f"Using the Instagram session from Firefox: {browser.LAST_IMPORTED_PROFILE}")
        if not browser.has_session(ctx):
            sys.exit(
                "Not logged in. Log in to Instagram in Firefox and rerun, "
                "or run `sugar login --force`."
            )
        print(f"Collecting {label}{kinds} for @{args.username} ... (this can take a few minutes)")
        if backfill:
            print(
                "First posts run: scrolling the whole grid once so older posts are found too."
            )
        reels = collect.collect_reels(
            ctx,
            args.username,
            max_scrolls=args.max_scrolls,
            limit=limit,
            known=known,
            stop_on_known=effective_stop,
            include_posts=include_posts,
            debug=args.debug,
        )

    if include_posts and reels:
        collect.mark_posts_backfilled(args.username)

    if not reels:
        if effective_stop:
            print("\nNo new reels found.")
            return []
        sys.exit(
            "No reels found. The account may have none, or Instagram changed its markup. "
            "Try the browser snippet in browser-snippet.js as a fallback."
        )

    paths = store.save(reels, args.username, merge=effective_stop)
    _publish_shared(args.username)
    dated = sum(1 for reel in reels if reel.taken_at is not None)
    estimated = sum(1 for reel in reels if reel.estimated)
    noun = "link(s)" if include_posts else "reel(s)"
    print(f"\nScraped {len(reels)} {'new ' if effective_stop else ''}{noun}")
    if estimated:
        print(
            f"Dates resolved for {dated}/{len(reels)} reels "
            f"({estimated} estimated from shortcodes, shown with ~)."
        )
    else:
        print(f"Dates resolved for {dated}/{len(reels)} reels.")
    if stop_on_known:
        saved = store.load(args.username)
        if saved:
            total = saved.get("count", len(saved.get("reels", [])))
            print(f"Archive now has {total} reels.")
    for path in paths:
        print(f"  {path}")
    print("\nNewest 5:")
    print(store.format_table([reel.to_dict() for reel in reels], limit=5))
    return reels


def _pull_shared(username: str, payload: dict | None) -> list[str]:
    """Merge the shared feed into the local archive; return newly pulled URLs."""
    if not remote.enabled_for(username):
        return []
    try:
        shared = remote.pull(username)
    except remote.RemoteError as exc:
        print(f"Shared feed skipped: {exc}")
        return []
    if not shared:
        return []
    before = store.shortcodes(payload)
    merged = store.merge_remote(payload, shared, username)
    fresh = [
        record
        for record in merged.get("reels", [])
        if str(record.get("shortcode") or "") not in before
    ]
    if not fresh:
        return []
    store.save_payload(merged, username)
    print(f"Pulled {len(fresh)} new link(s) from the shared feed.")
    return [str(record.get("url")) for record in fresh if record.get("url")]


def _publish_shared(username: str) -> None:
    if not remote.enabled_for(username):
        return
    try:
        result = remote.publish(username, store.load(username))
    except remote.RemoteError as exc:
        print(f"Share skipped: {exc}")
        return
    print(f"Shared feed updated: added {result.added}, now {result.total} reels.")


def cmd_list(args: argparse.Namespace) -> None:
    payload = store.load(getattr(args, "username", None))
    if not payload:
        sys.exit("Nothing saved yet. Run `sugar scrape` first.")
    reels = payload.get("reels", [])
    print(f"@{payload.get('username')} - {len(reels)} reels, scraped {payload.get('scraped_at')}\n")
    print(store.format_table(reels, limit=args.limit))


def cmd_download(args: argparse.Namespace) -> None:
    payload = store.load(getattr(args, "username", None))
    username = getattr(args, "username", None)
    if not username and payload:
        username = payload.get("username")
    if args.selection and args.selection.startswith("http"):
        urls = [args.selection]
    else:
        if not payload:
            sys.exit("Nothing saved yet. Run `sugar scrape` first.")
        reels = payload.get("reels", [])
        if not reels:
            sys.exit("The saved list is empty. Run `sugar scrape` again.")
        if args.selection:
            urls = select(args.selection, reels)
        else:
            print(store.format_table(reels))
            try:
                raw = input("\nPick a number (Enter = 1, 'all' = everything): ").strip()
            except (EOFError, KeyboardInterrupt):
                sys.exit("\nCancelled.")
            urls = select(raw or "1", reels)

    if not username and urls:
        match = re.search(r"instagram\.com/([^/]+)/(?:reel|p|tv)/", urls[0])
        if match:
            username = match.group(1)

    out_dir = Path(args.output).expanduser() if args.output else None
    cookie = browser.COOKIE_FILE if browser.COOKIE_FILE.exists() else None
    if cookie is None:
        print("No exported cookies found; trying without a session (public posts often work).")

    failures = download_many(
        urls,
        out_dir,
        cookie,
        account=username or "unfiled",
        audio=args.audio,
        images=args.images,
        video=args.video,
        both=args.both,
    )
    if failures:
        print(
            f"\n{failures}/{len(urls)} download(s) failed. "
            "If Instagram asked for login, run `sugar login`."
        )
        sys.exit(1)


def wants_images(url: str, *, images: bool, audio: bool, video: bool = False) -> bool:
    """True -> photos, False -> video or audio.

    ``--images`` always asks for photos and ``--audio`` always for audio. With
    ``--video``, ``--both`` or no flag at all the post decides: a reel is a
    video, and a /p/ post only has photos, so its photos are saved instead of
    failing on a missing video format.
    """
    if images:
        return True
    if audio:
        return False
    return "/p/" in url


def target_dir(
    url: str,
    out_dir: Path | None,
    account: str,
    *,
    images: bool,
    audio: bool,
    video: bool = False,
) -> tuple[Path, str]:
    kind = "images" if wants_images(url, images=images, audio=audio, video=video) else ("audio" if audio else "video")
    if out_dir is not None:
        directory = Path(out_dir)
    else:
        directory = browser.account_download_dir(
            account, audio=kind == "audio", images=kind == "images"
        )
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    return directory, kind


def download_many(
    urls: list[str],
    out_dir: Path | None,
    cookie: Path | None,
    *,
    account: str = "unfiled",
    audio: bool = False,
    images: bool = False,
    video: bool = False,
    both: bool = False,
) -> int:
    failures = 0
    for url in urls:
        directory, kind = target_dir(
            url, out_dir, account, images=images, audio=audio, video=video or both
        )
        print(f"\nDownloading {url}")
        try:
            if kind == "images":
                saved = downloader.download_images(url, directory, cookie)
                for path in saved:
                    print(f"  saved to {path}")
            else:
                path = downloader.download(url, directory, cookie, audio=kind == "audio")
                print(f"  saved to {path}")
        except downloader.DownloadFailed as exc:
            failures += 1
            print(f"  failed: {exc}")
    return failures


def select(selection: str, reels: list[dict]) -> list[str]:
    value = selection.strip().lower()
    if value in ("all", "*"):
        return [reel["url"] for reel in reels]
    if value in ("latest", "newest"):
        return [reels[0]["url"]]

    picked: list[int] = []
    for token in value.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            start, _, end = token.partition("-")
            picked.extend(range(_index(start, reels), _index(end, reels) + 1))
        else:
            picked.append(_index(token, reels))

    ordered = sorted(set(picked))
    if not ordered:
        raise SystemExit("No valid selection.")
    return [reels[index - 1]["url"] for index in ordered]


def _index(token: str, reels: list[dict]) -> int:
    try:
        index = int(token)
    except ValueError:
        raise SystemExit(f"Not a number: {token!r}") from None
    if not 1 <= index <= len(reels):
        raise SystemExit(f"Index {index} is out of range 1..{len(reels)}")
    return index
