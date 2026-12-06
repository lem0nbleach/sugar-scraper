"""Offline checks for link kinds, the archive, shared feed and download helpers.

Run with:  python -m unittest discover -s tests -v
Nothing here touches the network.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="sugar-tests-"))
os.environ.setdefault("SUGARSCRAPER_HOME", str(_TMP))
os.environ.setdefault("SUGARSCRAPER_DOWNLOADS", str(_TMP / "downloads"))

from sugarscraper import collect, download, remote, store  # noqa: E402


class FakePage:
    """Minimal stand-in for a Playwright page."""

    def __init__(self, hrefs):
        self.hrefs = list(hrefs)

    def eval_on_selector_all(self, selector, script):
        wanted = re.findall(r'href\*="([^"]+)"', selector)
        if not wanted:
            return list(self.hrefs)
        return [href for href in self.hrefs if any(item in href for item in wanted)]


class LinkKinds(unittest.TestCase):
    def test_hrefs(self):
        self.assertEqual(collect.kind_from_href("https://www.instagram.com/me/reel/AAA111/"), ("reel", "AAA111"))
        self.assertEqual(collect.kind_from_href("https://www.instagram.com/me/reels/AAA111/"), ("reel", "AAA111"))
        self.assertEqual(collect.kind_from_href("https://www.instagram.com/me/p/BBB222/"), ("post", "BBB222"))
        self.assertIsNone(collect.kind_from_href("https://www.instagram.com/me/"))

    def test_meta(self):
        self.assertEqual(collect.kind_from_meta({"product_type": "clips"}), "reel")
        self.assertEqual(collect.kind_from_meta({"product_type": "feed"}), "post")
        self.assertEqual(collect.kind_from_meta({"product_type": "carousel_container"}), "post")
        self.assertEqual(collect.kind_from_meta({"typename": "XDTGraphSidecar"}), "post")
        self.assertEqual(collect.kind_from_meta({"is_video": False}), "post")
        self.assertEqual(collect.kind_from_meta({"is_video": True}), "reel")
        self.assertIsNone(collect.kind_from_meta({}))

    def test_reel_url(self):
        reel = collect.Reel("me", "AAA111", 100, False, None)
        post = collect.Reel("me", "BBB222", 200, False, None, collect.KIND_POST)
        self.assertTrue(reel.url.endswith("/reel/AAA111/"))
        self.assertTrue(post.url.endswith("/p/BBB222/"))
        self.assertEqual(reel.to_dict()["kind"], "reel")
        self.assertEqual(post.to_dict()["kind"], "post")


class DomHarvest(unittest.TestCase):
    HREFS = [
        "https://www.instagram.com/me/reel/AAA111/",
        "https://www.instagram.com/me/p/BBB222/",
        "https://www.instagram.com/me/reel/AAA111/",
    ]

    def test_reels_only_by_default(self):
        self.assertEqual(collect.dom_links(FakePage(self.HREFS), False), [("reel", "AAA111")])

    def test_posts_when_enabled(self):
        self.assertEqual(
            collect.dom_links(FakePage(self.HREFS), True),
            [("reel", "AAA111"), ("post", "BBB222")],
        )

    def test_harvest_keeps_kinds(self):
        kinds, discovered = {}, {}
        added = collect.harvest_dom(FakePage(self.HREFS), discovered, kinds, True)
        self.assertEqual(added, ["AAA111", "BBB222"])
        self.assertEqual(kinds, {"AAA111": "reel", "BBB222": "post"})


class Archive(unittest.TestCase):
    def test_round_trip_keeps_kind(self):
        reel = collect.Reel("me", "AAA111", 100, False, None)
        post = collect.Reel("me", "BBB222", 200, False, None, collect.KIND_POST)
        store.save([post, reel], "me")
        records = {item["shortcode"]: item for item in store.load("me")["reels"]}
        self.assertEqual(records["AAA111"]["kind"], "reel")
        self.assertIn("/reel/AAA111/", records["AAA111"]["url"])
        self.assertEqual(records["BBB222"]["kind"], "post")
        self.assertIn("/p/BBB222/", records["BBB222"]["url"])


class SharedFeed(unittest.TestCase):
    def test_sanitize_keeps_kind(self):
        payload = {
            "username": "me",
            "reels": [
                {"shortcode": "AAA111", "kind": "reel", "taken_at": 1},
                {"shortcode": "BBB222", "kind": "post", "taken_at": 2},
                {"shortcode": "bad code", "kind": "reel"},
            ],
        }
        records = remote.sanitize_records("me", payload)
        self.assertEqual([item["shortcode"] for item in records], ["AAA111", "BBB222"])
        self.assertTrue(records[0]["url"].endswith("/reel/AAA111/"))
        self.assertTrue(records[1]["url"].endswith("/p/BBB222/"))
        self.assertEqual(records[1]["kind"], "post")


class PageImages(unittest.TestCase):
    def test_widest_candidate_per_slide(self):
        page = (
            '"image_versions2": {"candidates": ['
            '{"width": 150, "height": 150, "url": "https://cdn/a-150.jpg"}, '
            '{"width": 1080, "height": 1350, "url": "https://cdn/a-1080.jpg"}]}'
            '"image_versions2": {"candidates": ['
            '{"width": 640, "height": 800, "url": "https://cdn/b-640.jpg"}, '
            '{"width": 3024, "height": 4032, "url": "https://cdn/b-3024.jpg"}]}'
        )
        self.assertEqual(
            download._scan_page_images(page),
            ["https://cdn/a-1080.jpg", "https://cdn/b-3024.jpg"],
        )

    def test_display_url_then_og_image(self):
        self.assertEqual(
            download._scan_page_images('"display_url": "https://cdn/only.jpg"'),
            ["https://cdn/only.jpg"],
        )
        self.assertEqual(
            download._scan_page_images('<meta property="og:image" content="https://cdn/og.jpg">'),
            ["https://cdn/og.jpg"],
        )

    def test_avatars_are_ignored(self):
        page = '"display_url": "https://cdn/t51.2885-19/avatar.jpg"'
        self.assertEqual(download._scan_page_images(page), [])


class RenderedMedia(unittest.TestCase):
    HTML = (
        '<script type="application/json">' + json.dumps({
            "code": "CCC333",
            "video_versions": [
                {"width": 640, "url": "https://cdn/v-640.mp4"},
                {"width": 1080, "url": "https://cdn/v-1080.mp4"},
            ],
            "carousel_media": [
                {"code": "CCC333", "image_versions2": {"candidates": [
                    {"width": 640, "height": 800, "url": "https://cdn/c1-640.jpg"},
                    {"width": 1080, "height": 1350, "url": "https://cdn/c1-1080.jpg"}]}},
                {"code": "CCC333", "image_versions2": {"candidates": [
                    {"width": 1080, "height": 1350, "url": "https://cdn/c2-1080.jpg"}]}},
            ],
        }) + "</script>"
    )

    def test_video_and_slides(self):
        media = download.media_from_rendered(self.HTML, "CCC333")
        self.assertEqual(media["video"], "https://cdn/v-1080.mp4")
        self.assertEqual(media["code"], "CCC333")

    def test_images_keep_order(self):
        media = download.media_from_rendered(self.HTML)
        self.assertEqual(
            media["images"][:2],
            ["https://cdn/c1-1080.jpg", "https://cdn/c2-1080.jpg"],
        )

    def test_empty_page(self):
        self.assertEqual(download.media_from_rendered(""), {"video": None, "images": [], "code": None})


class VideoFromPage(unittest.TestCase):
    def test_escaped_json(self):
        page = r'{"video_url": "https:\/\/cdn.example\/v.mp4"}'
        self.assertEqual(download._video_from_page(page), "https://cdn.example/v.mp4")

    def test_og_video(self):
        page = '<meta property="og:video" content="https://cdn.example/og.mp4">'
        self.assertEqual(download._video_from_page(page), "https://cdn.example/og.mp4")

    def test_nothing(self):
        self.assertIsNone(download._video_from_page("<html></html>"))


class CookieScope(unittest.TestCase):
    def test_allowed(self):
        for url in (
            "https://www.instagram.com/p/AAA/",
            "https://scontent-fra3-1.cdninstagram.com/v/x.jpg",
            "https://video.xx.fbcdn.net/v/x.mp4",
        ):
            self.assertTrue(download._allowed_media_host(url), url)

    def test_blocked(self):
        for url in (
            "https://example.com/x.jpg",
            "https://notinstagram.com/x.jpg",
            "http://www.instagram.com/p/AAA/",
            "not a url",
        ):
            self.assertFalse(download._allowed_media_host(url), url)
