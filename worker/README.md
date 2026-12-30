# Shared feed Worker (Cloudflare)

A tiny Cloudflare Worker that turns GitHub into the shared "server" for sugarScraper
without ever exposing a token to clients.

- `GET /feeds/<username>` — returns the merged feed, read from `raw.githubusercontent.com`
  and cached for 60 s. No auth needed.
- `POST /feeds/<username>` — validates the posted reels, unions them with the current
  feed (dedupe by shortcode, newest-first), and commits `feeds/<username>.json` to the
  repo using a GitHub token held only here.
- Optional `X-Publish-Key` header when `PUBLISH_KEY` is set.
- On a GitHub 409/422 conflict it re-reads, re-merges, and retries up to 5 times, so
  two people syncing at once do not lose links.
- If a publish adds nothing and the feed is unchanged, no commit is made.

The feed lives at `feeds/<username>.json` in the repo. Because the repo is public,
clients can also read it straight from `raw.githubusercontent.com`.

## Which accounts are shared

`SHARED_USERS` (in `wrangler.toml`, comma-separated) is an allowlist. Only handles in it
are served or accepted; any other handle gets `404` on read and `403` on publish. It
defaults to `angelina.zhq`. The client enforces the same list via `SHARED_ACCOUNTS` in
`sugarscraper/remote.py`, so other accounts stay local-only even before the Worker check.

## One-time setup

1. Create a **fine-grained GitHub PAT**: Settings → Developer settings → Personal
   access tokens → Fine-grained. Scope it to **only** this repo
   (`lem0nbleach/sugar-scraper`) with **Contents: Read and write**. Set an expiry.
2. Install and log in:

   ```sh
   cd worker
   npm install
   npx wrangler login
   ```

3. Store the token as a secret (never in `wrangler.toml`):

   ```sh
   npx wrangler secret put GITHUB_TOKEN
   # optional but recommended: a shared key clients must send to publish
   npx wrangler secret put PUBLISH_KEY
   ```

4. Adjust `[vars]` in `wrangler.toml` if your repo/branch differ, then deploy:

   ```sh
   npx wrangler deploy
   ```

   Wrangler prints the Worker URL, for example
   `https://sugar-feed.your-name.workers.dev`.

## Point clients at it

Pick one:

- Environment variable `SUGARSCRAPER_FEED_URL=https://sugar-feed.your-name.workers.dev`, or
- `~/.sugar-scraper/remote.json`:

  ```json
  { "feed_url": "https://sugar-feed.your-name.workers.dev", "key": "your-publish-key" }
  ```

- Or bake the URL into `sugarscraper/remote.py` (`DEFAULT_FEED_URL`) and cut a release,
  so friends get it automatically.

Set `SUGARSCRAPER_NO_REMOTE=1` to turn sharing off on a machine.

## API

```sh
# read the merged feed
curl https://<worker>/feeds/angelina.zhq

# publish a local archive
curl -X POST https://<worker>/feeds/angelina.zhq \
  -H 'Content-Type: application/json' \
  -H 'X-Publish-Key: <key>' \
  -d '{"reels":[{"shortcode":"DgdAa94Rnv5","taken_at":1700000000}]}'
```

Only `shortcode` matters; the Worker rebuilds canonical URLs and drops anything
malformed. Reels are deduped by shortcode and sorted newest-first. An estimated date is
replaced when a later publish has an exact one.

## Notes

- The repo must stay public for anonymous `GET` reads. The token never leaves the Worker.
- Rotate `GITHUB_TOKEN` if it leaks; rotate `PUBLISH_KEY` and update `remote.json` on
  each client.
- Feeds contain only public Instagram URLs, but they are public. Per-account files keep
  one handle's list separate from another's.
