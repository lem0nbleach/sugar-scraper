# Sugar Scraper Windows installer

Builds a standard Inno Setup wizard with:

- per-user install (no admin/UAC)
- a Start Menu shortcut that Windows Search indexes
- an optional desktop shortcut
- an uninstaller
- the app plus the bundled 556-reel seed archive
- compressed cover-image previews loaded automatically for visible reels (no images in the repo)

## Build

1. Install [Inno Setup 6.3+](https://jrsoftware.org/isdl.php) on Windows.
2. Double-click `build-installer.bat`, or run:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\build-installer.ps1
   ```

3. The setup executable is `output\sugarScraper-Setup.exe`.

On the first install, the installer downloads Python 3.12 from python.org, then the
Python packages and Playwright's Firefox, so the target PC needs internet. Later
upgrades keep the existing `python\` and `venv\` and only reinstall the app package.
Uninstall keeps `{app}\downloads` and `%USERPROFILE%\.sugar-scraper` (cookies and data).

If setup fails, open `setup.log` in the install directory; it records the exact
failing command. The setup is not code-signed, so Windows may show SmartScreen:
**More info → Run anyway**.

## Release automation

Pushing a tag matching `v*` runs the **Build Windows installer** workflow. It
builds `sugarScraper-Setup.exe`, uploads it as an Actions artifact, and attaches
it to the matching GitHub release (creating the release if needed).

Installed copies check the latest release on launch and install it silently. The
portable zip does not auto-update; rerun `install.bat` after replacing the folder.

```sh
git tag -a v0.1.23 -m "Sugar Scraper v0.1.23"
git push origin main v0.1.23
```
