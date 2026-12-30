# Changelog

All notable changes to Sugar Scraper.

## [0.2.0] - 2026-12-29

### Added

- **Downloads library page**
  - Full-page in-app file browser using the same cover-tile grid as Reels.
  - Filter by media type (`All types`, `Videos`, `Audio`) and account, including loose media files in the downloads root.
  - Search by shortcode, filename, account, or media type; sort `Newest` / `Oldest`.
  - Tile thumbnails are extracted from downloaded videos with ffmpeg and cached as compressed JPEGs; audio reuses the matching video thumbnail or shows an audio placeholder.
  - Actions for `Open`, `Reveal`, `Copy file`, `Copy path`, `Copy link`, `Open on Instagram`, and `Delete` (with confirmation dialog and Delete-key support).
  - Multi-select, Ctrl+A, Escape to clear, right-click context menu, and automatic refresh after downloads or sync finish.
- **In-app video preview**
  - Play/pause looping video preview for the selected reel without keeping a file in Downloads.
  - Draggable progress scrubber with elapsed/total time.
  - Sound on by default with mute toggle and per-preview volume slider; Windows uses waveOut software volume, with an ffplay fallback on other platforms where available.
  - Temporary preview clips are removed when the selection changes or the app closes.
- **Copy video to clipboard without saving**
  - Downloads to a temporary clipboard slot and places the video on the system clipboard as a file copy.
  - Previous clipboard slots are cleaned up, while the active slot is kept until the clipboard no longer references it.
- **Activity log on both pages**
  - The Activity log stays visible on the Downloads page as well as Reels.
  - Downloads copy/delete actions are logged.
- **Posting calendar**
  - Docked side-by-side calendar with pop-out window support on Reels.
  - Sort order synced between the tile grid and calendar; sent reels are highlighted in green.
  - Responsive sizing and auto-hide on narrow windows; month cells are capped so they no longer grow oversized.
  - Downloads page calendar showing only downloaded, dated reels (video/audio files for the same reel count once, and type/account filters apply).
  - Clicking a date filters the Downloads grid, with a clearable date chip.
  - Calendar toggle state carries across Reels and Downloads; sidebar button now toggles `Show calendar` / `Hide calendar` in its own sidebar section.
- **Sent tracking**
  - Mark reels sent/unsent from the grid, preview, or context menu.
  - Persisted per account in `sent.json`, with `All` / `Unsent` / `Sent` filters.
- **New Reels tile grid**
  - Square cover tiles with responsive columns down to 1 in narrow windows.
  - Click, Ctrl/Shift multi-select, drag-select, Select all, copy link, context menu, and double-click to copy video.
- **Collapsible sidebar**
  - Hamburger toggle with responsive auto-collapse and a collapsed rail with `Files` and `Cal` shortcuts.
  - Added `Reels` / `Downloads` view navigation; `Fetch previews` moved into the Capture section.
- **Readable post dates**
  - Post dates are formatted like `Dec 2, 2026 · 4:40 PM`.

### Changed

- Replaced the old reel list table with the custom cover-tile grid.
- Unified newest/oldest sorting between the reel grid and calendar.
- Sync now pulls the shared feed before requiring an Instagram login, so viewers without an account can still receive new links.
- Refreshed the dark UI styling, layout spacing, pane behavior, and control styling.

### Fixed

- Preview no longer disappears on narrow windows; the calendar auto-hides instead and the tile grid can drop to one column.
- Activity log no longer shows the white Tk focus-highlight border.
- Removed leftover descriptive captions from the sidebar and preview state.
