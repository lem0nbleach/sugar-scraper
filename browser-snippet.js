/* sugarScraper - browser console collector
 *
 * Use this when you do not want to install anything:
 *   1. Log in to instagram.com in this browser.
 *   2. Open https://www.instagram.com/angelina.zhq/reels/
 *   3. Open DevTools (F12) -> Console, paste this whole file, press Enter.
 *   4. Wait for the "done" log; the newest-first URLs are copied to your clipboard.
 *
 * It hooks fetch/XHR so Instagram's own pagination responses are parsed for
 * shortcodes and upload timestamps, then scrolls the grid to the bottom.
 */
(async () => {
  const USER = "angelina.zhq";
  const MAX_SCROLLS = 400;
  const SETTLE = 4;

  if (!location.pathname.startsWith(`/${USER}/`)) {
    console.warn(`Open https://www.instagram.com/${USER}/reels/ first.`);
  }

  const found = new Map(); // shortcode -> { ts, owner }

  const absorb = (root) => {
    const stack = [root];
    while (stack.length) {
      const node = stack.pop();
      if (Array.isArray(node)) {
        for (const value of node) if (value && typeof value === "object") stack.push(value);
        continue;
      }
      if (!node || typeof node !== "object") continue;

      const code = node.code || node.shortcode;
      let ts = node.taken_at_timestamp ?? node.taken_at ?? null;
      if (typeof ts === "string") {
        const parsed = Date.parse(ts);
        ts = Number.isFinite(parsed) ? Math.floor(parsed / 1000) : null;
      }

      if (typeof code === "string" && Number.isFinite(ts)) {
        let owner = null;
        for (const key of ["owner", "user"]) {
          const candidate = node[key];
          if (candidate && typeof candidate === "object" && typeof candidate.username === "string") {
            owner = candidate.username;
            break;
          }
        }
        const previous = found.get(code) || {};
        found.set(code, { ts: previous.ts ?? ts, owner: previous.owner || owner });
      }

      for (const key of Object.keys(node)) {
        const value = node[key];
        if (value && typeof value === "object") stack.push(value);
      }
    }
  };

  const originalFetch = window.fetch;
  window.fetch = function (...args) {
    const promise = originalFetch.apply(this, args);
    try {
      const request = args[0];
      const url = typeof request === "string" ? request : (request && request.url) || "";
      if (/graphql|\/api\/v1\//.test(url)) {
        promise
          .then((response) => response.clone().json().then(absorb).catch(() => {}))
          .catch(() => {});
      }
    } catch (_) {}
    return promise;
  };

  const originalOpen = XMLHttpRequest.prototype.open;
  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.__sugarUrl = url;
    return originalOpen.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.send = function (...args) {
    if (/graphql|\/api\/v1\//.test(String(this.__sugarUrl || ""))) {
      this.addEventListener("load", () => {
        try {
          absorb(JSON.parse(this.responseText));
        } catch (_) {}
      });
    }
    return originalSend.apply(this, args);
  };

  const domSeen = new Map(); // shortcode -> discovery order

  const harvest = () => {
    document.querySelectorAll('a[href*="/reel/"]').forEach((anchor) => {
      const code = (anchor.href.match(/\/reels?\/([A-Za-z0-9_-]+)/) || [])[1];
      if (code && !domSeen.has(code)) domSeen.set(code, domSeen.size);
    });
  };

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  let lastHeight = -1;
  let stable = 0;
  for (let i = 0; i < MAX_SCROLLS; i++) {
    harvest();
    const before = domSeen.size;
    const links = document.querySelectorAll('a[href*="/reel/"]');
    const last = links[links.length - 1];
    if (last) last.scrollIntoView({ block: "end" });
    window.scrollTo(0, document.body.scrollHeight);
    await sleep(1200);
    harvest();
    const height = document.body.scrollHeight;
    const grew = domSeen.size > before || height !== lastHeight;
    stable = grew ? 0 : stable + 1;
    lastHeight = height;
    if (stable >= SETTLE) break;
  }
  harvest();

  const domCodes = [...domSeen.keys()];

  const codes = [
    ...new Set(
      domCodes.length
        ? domCodes
        : [...found.entries()]
            .filter(([, meta]) => (meta.owner || "").toLowerCase() === USER.toLowerCase())
            .map(([code]) => code),
    ),
  ];

  const rows = codes
    .map((code, index) => {
      const meta = found.get(code) || {};
      return { code, ts: Number.isFinite(meta.ts) ? meta.ts : null, index };
    })
    .sort((a, b) => {
      if (a.ts !== null && b.ts !== null) return b.ts - a.ts;
      if (a.ts === null && b.ts === null) return a.index - b.index;
      return a.ts === null ? 1 : -1;
    });

  const base = `https://www.instagram.com/${USER}/reel/`;
  const report = rows.map((row, index) => ({
    n: index + 1,
    posted: row.ts ? new Date(row.ts * 1000).toISOString() : "unknown",
    url: `${base}${row.code}/`,
  }));

  console.table(report);
  const text = report.map((row) => row.url).join("\n");
  try {
    await navigator.clipboard.writeText(text);
    console.log(`Done. ${report.length} reel links copied to clipboard.`);
  } catch (_) {
    console.log(`Done. ${report.length} reel links:`);
    console.log(text);
  }
  return report;
})();
