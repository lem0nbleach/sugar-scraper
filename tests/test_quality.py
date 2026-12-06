"""The downloader must ask yt-dlp for the best stream it can merge."""

import unittest

from sugarscraper import download


class QualityPreference(unittest.TestCase):
    def test_video_selector_prefers_separate_streams(self):
        self.assertTrue(download.VIDEO_FORMAT.startswith("bestvideo+bestaudio"))
        self.assertIn("bestvideo*+bestaudio", download.VIDEO_FORMAT)

    def test_audio_selector_prefers_best_audio(self):
        self.assertTrue(download.AUDIO_FORMAT.startswith("bestaudio"))

    def test_best_video_breaks_ties_by_bitrate(self):
        nodes = [
            {
                "video_versions": [
                    {"width": 720, "height": 1280, "bitrate": 900, "url": "https://cdn.example/low.mp4"},
                    {"width": 720, "height": 1280, "bitrate": 1600, "url": "https://cdn.example/high.mp4"},
                ]
            }
        ]
        self.assertEqual(download._best_video(nodes), "https://cdn.example/high.mp4")

    def test_best_video_prefers_the_larger_frame(self):
        nodes = [
            {
                "video_versions": [
                    {"width": 720, "height": 1280, "bitrate": 9000, "url": "https://cdn.example/small.mp4"},
                    {"width": 1080, "height": 1920, "bitrate": 1200, "url": "https://cdn.example/big.mp4"},
                ]
            }
        ]
        self.assertEqual(download._best_video(nodes), "https://cdn.example/big.mp4")


if __name__ == "__main__":
    unittest.main()
