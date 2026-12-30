# Sugar Scraper

Small, local automation for one public Instagram profile:

1. **Collect** every reel link, ordered by post date, newest first.
2. **Download** any collected link to an `.mp4` in one command.

Default target: `https://www.instagram.com/angelina.zhq`. In the GUI, click the handle at
the top left, type any other handle (or paste a profile URL), and press Enter or **Load**.
On the CLI, pass `-u <username>` or change `DEFAULT_USERNAME` in `sugarscraper/cli.py`.

## Read this first

- Instagram's Terms of Use prohibit automated scraping. This also applies to public
  profiles. Only run this against an account you own or have explicit permission
  from, and do not re-publish other people's videos.
- The saved browser profile and cookie file contain full account credentials.
  Keep `~/.sugar-scraper/` private and never commit it.

## Requirements

- [Nix](https://nixos.org/) with flakes enabled (this repo ships a `flake.nix`)
- [direnv](https://direnv.net/) (optional but recommended)
- Firefox, logged in to Instagram (for the session import)

Everything else - Python, Playwright (with a Firefox build) and yt-dlp - comes from
the Nix dev shell. Nothing is installed globally and no virtualenv is needed.

## Install (Linux / Nix)

```bash
direnv allow          # loads the flake dev shell in this directory
```

That is one-time per checkout. Every shell in the repo then gets `python`, `playwright`,
`yt-dlp`, and a `sugar` wrapper. On NixOS, flakes need to be enabled:

```nix
nix.settings.experimental-features = [ "nix-command" "flakes" ];
```

Without direnv, the same environment is available with `nix develop`.

<details>
<summary>Without Nix</summary>

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e .
playwright install firefox chromium
```

</details>

## Use

```bash
# One command: login -> scrape new reels -> download them.
sugar run

# One command: login -> scrape new reels only.
sugar sync

# Optional cap on new reels.
sugar run -n 5
sugar sync -n 20

# Step by step.
sugar login               # reuse the Instagram login from Firefox
sugar scrape              # collect every reel link, newest first
sugar list

# Download.
sugar download            # interactive picker
sugar download 1          # newest
sugar download 1-5        # five most recent
sugar download all        # everything
sugar download 1 --audio  # audio only (mp3)
sugar download https://www.instagram.com/angelina.zhq/reel/DgdAa94Rnv5/
```

Any handle works on the CLI too. Each account is archived separately under
`data/<username>/`, so switching handles never mixes or overwrites another account:

```bash
sugar scrape -u some.friend
sugar list -u some.friend
sugar download -u some.friend 1
```

The app still opens on `angelina.zhq` by default; type a different handle to view or sync
it. In the GUI, typing a handle and pressing Enter (or **Load**) shows that account's
saved reels, and **Sync new reels** pulls them.

`sugar scrape --headless` runs the collector without a window. Headful is more reliable
when Instagram throws a challenge.

The `sugar` command is a thin wrapper around `python -m sugarscraper`, so both forms work.

`sugar login` reads the `instagram.com` cookies from your Firefox profile and passes
them to the automation browser, so your password manager and normal Firefox login keep
working. If Firefox has no Instagram session, `sugar login` falls back to opening a
window in Playwright's Firefox build; `sugar login --force` does that directly. Pass
`--browser chromium` to `login` or `scrape` to drive Chromium instead.

`sugar run` and `sugar sync` fold login and scrape into one step. They walk the reels
newest-first and stop as soon as they reach a shortcode already in the archive, so they
only fetch new links. `-n/--count` is an optional cap. `run` downloads only those new
links; if there are none, it says so and stops. `sugar scrape` still replaces the whole
list.

## Previews

Cover images are deliberately not committed to the repo. For every reel, synced or
bundled, the GUI first asks Instagram's oEmbed endpoint for a 640 px thumbnail. If
that fails, it uses the image URL captured during sync; for older links without one,
it falls back to yt-dlp's thumbnail-only mode:

```bash
yt-dlp --skip-download --write-thumbnail <reel-url>
```

Every cover is re-encoded with Pillow into a 48x72 list thumbnail and a preview capped
at 260x400, using JPEG quality 72 and 64 respectively. A typical preview is roughly
8-15 KB, so the full 556-reel archive is roughly 5-8 MB. Older previews are
recompressed once on startup after this change. They are stored under
`~/.sugar-scraper/thumbnails/`; the archive itself never contains image files.

The GUI loads the selected reel's preview automatically, preloads the first visible
screenful, and queues more as you scroll. Failed covers go into a 6-hour backoff so a
bad request is not retried on every launch. Use **Fetch previews** when you want to
force a full backfill of the bundled 556-reel archive; it is resumable, so covers that
already exist are skipped.

## Shared feed (optional)

Friends can share one archive automatically. Sharing is on by default for
**`angelina.zhq` only**; every other handle stays local. For that account, **every
sync** first pulls the shared list and merges it into the local archive, then pushes the
local archive back so the feed stays the union of everyone's finds. Dedupe is by
shortcode, ordering stays newest-first, and an estimated date is replaced once an exact
one appears.

GitHub is the storage, but GitHub refuses anonymous writes, and shipping a token in the
app would hand it to everyone. So a small Cloudflare Worker holds the token instead:

```mermaid
flowchart TD
    A[Friend clicks Sync] --> B[GET Worker feed] --> C[Merge by shortcode into local archive]
    C --> D[Scrape Instagram for new reels]
    D --> E[POST local archive to Worker]
    E --> F[Worker validates + merges + commits feeds/username.json]
    F --> G[Other clients pull on their next sync]
```

- Worker setup and deployment (to run your own): [`worker/README.md`](worker/README.md).
- The app ships pointing at `https://sugar-feed.fishstall.net`; override it with
  `SUGARSCRAPER_FEED_URL` or `~/.sugar-scraper/remote.json`
  (`{"feed_url": "...", "key": "..."}`).
- Set `SUGARSCRAPER_NO_REMOTE=1` to disable sharing on a machine.
- Only `angelina.zhq` is shared. To share a different handle, add it to `SHARED_ACCOUNTS`
  in `sugarscraper/remote.py` and `SHARED_USERS` in `worker/wrangler.toml`, then
  redeploy the Worker.
- Pulls and publishes are best-effort: if the Worker is down, sync still works and the
  log says `Shared feed skipped` / `Share skipped`.
- Feeds are per-account (`feeds/<username>.json`) and public, since the repo is public.

## Share with Windows friends

### Standard installer (recommended)

The `installer/` folder builds a normal Windows setup wizard with Start Menu and
optional desktop shortcuts, Windows Search integration and an uninstaller:

1. On a Windows machine, install **Inno Setup 6.3+** from
   <https://jrsoftware.org/isdl.php>.
2. Double-click `installer\build-installer.bat`, or run
   `powershell -ExecutionPolicy Bypass -File installer\build-installer.ps1`.
3. Distribute `installer\output\sugarScraper-Setup.exe`.

If you do not have a Windows machine, run the **Build Windows installer** workflow from
the GitHub Actions tab (or push a `v*` tag). The setup exe is uploaded as an artifact.

The installer is per-user (no UAC), creates the shortcuts, and downloads Python 3.12
from python.org plus the packages and Playwright Firefox during setup, so the target PC
needs internet.
Uninstall keeps `downloads\` and `%USERPROFILE%\.sugar-scraper`. The setup is not
code-signed, so SmartScreen may ask: **More info → Run anyway**.

The Windows app checks GitHub Releases on launch. When a newer release exists, it
offers a one-click update: it downloads `sugarScraper-Setup.exe`, runs it silently,
and reopens the app. Starting with v0.1.4, updates reuse the installed Python runtime
and virtualenv, so they do not redownload Python or Playwright Firefox. User data in
`%USERPROFILE%\.sugar-scraper\` and `downloads\` is never touched.

Running the installer again is an upgrade, not a second install. The stable `AppId`,
`UsePreviousAppDir=yes`, and identical shortcut names replace the existing install in
place. Keep the default directory to avoid leaving an old copy behind. The automatic
updater closes the app before installing; for a manual upgrade, close the app first if
Windows reports a file in use.

Automatic updates start with **v0.1.4**. Friends on v0.1.3 or older need one manual
install of v0.1.4. Builds **v0.1.5 through v0.1.7** use the older update helper and
should install **v0.1.8** manually once. Builds **v0.1.8 through v0.1.12** could try to
upgrade while the app was still exiting, which left the app on the old version, so
install **v0.1.13** manually once. From v0.1.13 on, the helper waits for the app to
exit, re-runs the environment setup if the package version did not change, verifies the
new version, and reports a dialog if it could not finish. If an update does not
finish, check `%TEMP%\sugarScraper-update.log` and the install directory's `setup.log`.

### Portable zip (fallback)

The repo is self-contained apart from Python:

1. Install **Python 3.10+** from <https://www.python.org/downloads/windows/> and tick
   *Add python.exe to PATH* during setup.
2. Unzip the project folder.
3. Double-click **`install.bat`** once. It creates `.venv`, installs the Python packages
   and downloads Playwright's Firefox build.
4. Log in either at <https://www.instagram.com> in Firefox (your password manager works)
   or with the GUI's **Login** button.
5. Double-click **`sugar-gui.bat`**.

The GUI opens with the bundled archive (`sugarscraper/seed/links.json`, 556 reels):

- **Login** opens Playwright's Firefox for a manual login and waits until the session is
  saved. Use this if Firefox has no Instagram session.
- **Sync new reels** walks the reels newest-first, stops at the first shortcode already
  in the archive, and merges only the new links into
  `%USERPROFILE%\.sugar-scraper\data\<handle>\links.json`. It also fetches compressed
  cover images for the new reels. Downloading is a separate step below.
- **Fetch previews** forces a full backfill of cover images for old or bundled reels.
  The seed archive intentionally ships without images. Visible rows load automatically
  in the background, and the selected reel gets its preview as soon as you click it.
- **Sort** toggles the list between newest-first and oldest-first. It only changes the
  view; the stored archive and download indexes stay the same.
- **Select all / Clear** work on the rows currently shown. The checkbox column marks
  individual reels. **Download checked (N)** saves video; **Download audio** saves just
  the audio as mp3. Downloads go to `downloads/<handle>/video` and
  `downloads/<handle>/audio`, so each account has its own folder.
- **Download selected** saves the checked reels as video; if none are checked, it uses
  the highlighted row.
- **Copy** works three ways: the **COPY** cell at the end of any row (one click),
  right-click → **Copy link** (or **Ctrl+C** for all selected rows), or the **Copy link**
  button in the preview pane.
- **Posting calendar** opens a month-by-month view. Each date shows one dot per reel and
  darker cells for busier days; pick a year from the dropdown, hover for details, or
  click a date to copy every link posted that day.
- **Check for updates** checks GitHub Releases; the app also checks automatically on
  launch and offers to install a newer version.
- **Open downloads folder** opens `downloads\`.

The right-hand preview pane shows the compressed cover for the selected reel. The
list shows a 48x72 thumbnail, the posted date, the reel URL, and a COPY cell. Selecting
a row draws an accent bar on its thumbnail and loads the larger preview. Use the search
box to filter the archive by URL, shortcode or date. Right-click a row for copy,
download, and open shortcuts; Ctrl+C copies the selected links. Select all applies to
the currently shown rows, so search first if you want a subset. The posting calendar is
a separate window; it follows the active account and updates when you sync.

`install.bat` is idempotent; run it again after updating the folder. Portable copies do
not auto-update; replace the folder, then run `install.bat` again. If the GUI exits
immediately, run **`sugar-gui-debug.bat`** to see the traceback.

`sync` and `run` merge into the archive; `sugar scrape` replaces it. The CLI is still
available as `.venv\Scripts\sugar.exe` (for example `.venv\Scripts\sugar.exe scrape`).
The first `Sync` needs an Instagram session — log in to Instagram in Firefox or click
**Login** in the GUI. Downloads of public reels work without a session, but the session
avoids login walls and gives better quality.

On Linux/Nix, the same UI is available with `sugar-gui` or
`python -m sugarscraper.gui`.

## Where things live

| Path | Contents |
| --- | --- |
| `~/.sugar-scraper/profiles/firefox/` | Playwright Firefox profile |
| `~/.sugar-scraper/profiles/chromium/` | Playwright Chromium profile (`--browser chromium`) |
| `~/.sugar-scraper/cookies.txt` | Netscape cookie jar imported from Firefox, used by yt-dlp |
| `~/.sugar-scraper/thumbnails/` | compressed JPEG covers, fetched on the user's machine |
| `~/.sugar-scraper/data/<username>/links.json` | per-account newest-first list with timestamps |
| `~/.sugar-scraper/data/<username>/links.txt` | plain newest-first URL list, one per line |
| `~/.sugar-scraper/data/<username>/links.csv` | same data as a spreadsheet |
| `~/.sugar-scraper/data/state.json` | last account used (CLI default) |
| `~/.sugar-scraper/remote.json` | optional shared-feed URL and publish key |
| `sugarscraper/seed/links.json` | bundled archive used until `angelina.zhq` is first saved |
| `./downloads/<username>/video/` | downloaded `.mp4` files, one folder per account |
| `./downloads/<username>/audio/` | downloaded `.mp3` audio, one folder per account |

Override the app directory with `SUGARSCRAPER_HOME` and the download directory with
`SUGARSCRAPER_DOWNLOADS`. On the CLI, `-o` overrides the per-account folder.

## How the ordering works

The collector opens the profile's Reels tab in a logged-in browser, scrolls until the
grid stops growing, and records the shortcode of every `/reel/...` link as it appears.
Links are accumulated on every scroll step, so a virtualised grid that only keeps the
last few rows mounted still yields the full list. Instagram's own XHR/fetch responses
are parsed alongside that, which gives each shortcode an upload timestamp. The list is
then sorted by timestamp descending.

Sorting by timestamp rather than by on-screen position matters because **pinned reels**
stay at the top of the grid regardless of age. The timestamps put them back in real
chronological order. If a timestamp is missing, the link falls back to grid order and
lands after the dated entries.

Instagram does not always include `taken_at` in the reels timeline responses. When it
is missing, the collector derives the timestamp from the shortcode itself: Instagram
shortcodes are base64-encoded media IDs and the upper bits are the upload time. These
dates are marked with `~` in the table and carry `"estimated": true` in `links.json`.
The derived values are monotonic with upload order, so the newest-first ordering is
still correct.

Every save deduplicates by shortcode. Sync uses that same key: because the grid is
newest-first, reaching a reel that is already stored means the older reels are already
in the archive, so the sync stops there. If you ever need to rebuild a gapped archive,
run `sugar scrape` for a full replacement.

## Firefox session import

`sugar` never asks for your Instagram password. On startup it looks for
`cookies.sqlite` in your Firefox profiles, reads only rows whose host is `instagram.com`,
and copies them into the Playwright context and into `cookies.txt` for yt-dlp. It
checks, in order:

- `~/.mozilla/firefox` (normal Linux install)
- `~/.var/app/org.mozilla.firefox/.mozilla/firefox` (Flatpak)
- `~/snap/firefox/common/.mozilla/firefox` (Snap)
- `~/Library/Application Support/Firefox` (macOS)
- `%APPDATA%\Mozilla\Firefox` (Windows)

Firefox stores cookie values unencrypted in its local profile, so this works even if
Firefox is running; the tool never touches cookies for other sites. If you would rather
keep the automation session separate, use `sugar login --force` and log in inside the
Playwright Firefox window (no extensions are available there).

## Downloading, and why this provider

The downloader is **yt-dlp**, invoked in-process with the Instagram cookies imported
from your Firefox profile. That means:

- no third-party site receives the link,
- no per-download fee,
- the same session that lets you see the reels also lets yt-dlp fetch them.

Other options, in case you want to compare:

| Option | Cost | Your IG login needed | Automated link -> file | Notes |
| --- | --- | --- | --- | --- |
| **yt-dlp** (bundled) | free | optional; better with | yes | Actively maintained, handles Instagram's current player, best default. |
| Instaloader | free | yes | yes, including bulk profile archives | Great for archiving a whole profile, including post metadata. |
| gallery-dl | free | optional | yes | Another solid CLI downloader with Instagram support. |
| cobalt (self-hosted) | free | sometimes | yes, JSON API | Open-source downloader service; run it yourself. Public instances often require auth or block Instagram. |
| RapidAPI "Instagram downloader" vendors | paid per request | no | yes, returns direct media URLs | Convenient but every link goes to a third party, and quality/uptime varies. |
| ssstik / snapinsta / similar sites | free | no | no, manual | What you are doing now. No stable API, so it cannot be scripted reliably. |

Swapping the downloader is contained to `sugarscraper/download.py`: any service that
takes a reel URL and returns bytes can replace `yt_dlp` there.

## Zero-install fallback: run it in your browser console

If you already have a logged-in Instagram tab and do not want Python:

1. Open `https://www.instagram.com/angelina.zhq/reels/`.
2. DevTools -> Console, paste the entire contents of `browser-snippet.js`, press Enter.
3. Wait for the grid to finish scrolling. The script prints a table and copies the
   newest-first URL list to your clipboard.

The snippet hooks Instagram's own `fetch`/XHR so it sees the same shortcodes and
timestamps the Python collector does, and sorts them the same way.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| "Not logged in" / login page every time | Log in to Instagram in Firefox, then rerun `sugar login`. If Firefox has no session, use `sugar login --force`. |
| `No Instagram session found in Firefox` | Open Instagram in Firefox and confirm you are logged in. Flatpak, Snap, macOS and Windows profile paths are also scanned. |
| Firefox import fails while Firefox is running | Close Firefox, rerun `sugar login`, or use `--force`. On Windows the cookie DB can be locked. |
| Dates show `unknown` or the list is short | Run `sugar scrape --debug`; it prints parsed API responses, unique media, date fields and link counts. Dates marked `~` are estimated from the shortcode; `unknown` means the shortcode could not be decoded. Share those lines if it persists. |
| Automation browser asks for a password | That is `--force` mode; Firefox extensions are not available in Playwright's build. Log in to Firefox instead and rerun `sugar login`. |
| `sugar scrape` finds 0 reels | The profile may have no reels, or Instagram changed its markup. Try `browser-snippet.js`; if that also finds none, open the tab manually and confirm reels are visible. |
| Download says login required | Session expired. Re-run `sugar login`; `cookies.txt` is rewritten on every browser run. |
| Browser profile is locked | Another `sugar` command is still running. Close it (or the leftover browser window) and retry. |
| `Executable doesn't exist` from Playwright | Run `direnv allow` (or `nix develop`) so `PLAYWRIGHT_BROWSERS_PATH` is set. For pip installs, run `playwright install`. |
| `direnv` refuses the shell | Enable flakes (see Install), then `direnv allow` again. |
| Rate limited / empty pages while scrolling | Wait a while and retry with fewer scrolls (`--max-scrolls 50`). |

### Diagnosing a stuck update

If **Update to vX** downloads and "restarts" but the app comes back on the old
version, run the diagnostics collector and send the report. It works on any installed
version, including old ones whose updater is broken:

1. **Start Menu → `Sugar Scraper update diagnostics`** (v0.1.18+), or
2. download and double-click
   [`tools/debug-update.bat`](https://raw.githubusercontent.com/lem0nbleach/sugar-scraper/main/tools/debug-update.bat),
   or run `tools\debug-update.bat` from the project folder.

The collector writes `sugarScraper-update-report.txt` to the Desktop and opens it. It
gathers the installed module and dist versions, the app source version, the setup
markers, the latest GitHub release, and every relevant log:
`sugarScraper-update-launch.log` (did Python start the helper),
`sugarScraper-update.log` (helper steps), `setup.log` (pip/playwright transcript), the
newest Inno `Setup Log*.txt`, and the newest generated helper script. It contains no
passwords or cookies.

Power users can skip the batch and run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\debug-update.ps1
```

## Project layout

```
sugarScraper/
├── .github/workflows/windows-installer.yml
├── sugarscraper/
│   ├── browser.py      # Playwright profiles + cookie export
│   ├── firefox.py      # reads cookies.sqlite from your real Firefox
│   ├── collect.py      # scrolling, response capture, date ordering
│   ├── download.py     # yt-dlp video wrapper
│   ├── thumbs.py       # cover-only fetch + JPEG compression
│   ├── store.py        # JSON / CSV / TXT output + bundled seed fallback
│   ├── remote.py       # shared feed pull/publish + sanitizing
│   ├── updater.py      # GitHub release check + silent installer handoff
│   ├── gui.py          # Tkinter desktop UI
├── worker/             # Cloudflare Worker that merges feeds into GitHub
├── tools/              # Windows update diagnostics (debug-update.bat/.ps1)
│   ├── assets/sugarScraper.ico
│   ├── cli.py          # sugar login | scrape | sync | run | list | download
│   └── seed/links.json # shipped scraped archive
├── browser-snippet.js  # no-install console version
├── bin/sugar           # wrapper for `python -m sugarscraper`
├── bin/sugar-gui       # wrapper for `python -m sugarscraper.gui`
├── install.bat         # Windows portable first-run setup
├── sugar-gui.bat       # Windows portable GUI launcher
├── sugar-gui-debug.bat # Windows portable GUI launcher with a console
├── installer/
│   ├── sugarScraper.iss     # Inno Setup wizard
│   ├── setup-env.ps1        # hidden Python/package/browser setup
│   ├── build-installer.ps1  # compiles the setup exe
│   ├── build-installer.bat  # double-click wrapper
│   └── assets/sugarScraper.ico
├── flake.nix           # Python + Playwright + Firefox/Chromium + yt-dlp
├── .envrc              # `use flake`
├── .gitattributes      # CRLF for .bat/.ps1/.iss
├── pyproject.toml
└── requirements.txt
```
