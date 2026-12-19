// sugarScraper shared feed Worker.
//
//   GET  /feeds/<username>  -> merged feed JSON (public, cached, no auth)
//   POST /feeds/<username>  -> union the posted list into the feed and commit it
//
// The GitHub token lives only in this Worker. Clients never see it.
//
// Secrets: GITHUB_TOKEN (fine-grained PAT, Contents: Read and write),
//          PUBLISH_KEY  (optional; when set, POST must send X-Publish-Key)
// Vars:    GITHUB_REPO, GITHUB_BRANCH, FEED_DIR

const SHORTCODE = /^[A-Za-z0-9_-]{5,20}$/;
const USERNAME = /^[A-Za-z0-9._]{1,30}$/;
const MAX_REELS = 20000;
const MAX_ATTEMPTS = 5;

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, X-Publish-Key",
};

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS });
    }

    if (url.pathname === "/" || url.pathname === "") {
      return textResponse("sugarScraper shared feed is running.", 200);
    }

    const match = url.pathname.match(/^\/feeds\/([^/]+)\/?$/);
    if (!match) {
      return textResponse("Not found.", 404);
    }

    const username = decodeURIComponent(match[1]).trim();
    if (!USERNAME.test(username)) {
      return textResponse("Invalid username.", 400);
    }

    if (!isShared(env, username)) {
      if (request.method === "GET") {
        return textResponse("Not found.", 404);
      }
      return textResponse("This account is not shared.", 403);
    }

    try {
      if (request.method === "GET") {
        return await handleGet(env, username);
      }
      if (request.method === "POST") {
        return await handlePost(request, env, username);
      }
      return textResponse("Method not allowed.", 405);
    } catch (error) {
      return textResponse(`Error: ${error.message}`, 500);
    }
  },
};

async function handleGet(env, username) {
  const path = feedPath(env, username);
  const raw = `https://raw.githubusercontent.com/${env.GITHUB_REPO}/${env.GITHUB_BRANCH}/${path}`;

  const response = await fetch(raw, {
    headers: { "User-Agent": "sugarScraper-feed-worker" },
  });

  if (response.status === 404) {
    return jsonResponse({ username, count: 0, reels: [] }, 200);
  }
  if (!response.ok) {
    return textResponse(`Could not read feed: HTTP ${response.status}`, 502);
  }

  return new Response(await response.text(), {
    status: 200,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "public, max-age=30",
      ...CORS,
    },
  });
}

async function handlePost(request, env, username) {
  if (env.PUBLISH_KEY) {
    const key = request.headers.get("X-Publish-Key") || "";
    if (key !== env.PUBLISH_KEY) {
      return textResponse("Invalid publish key.", 401);
    }
  }

  let incoming;
  try {
    incoming = await request.json();
  } catch {
    return textResponse("Body must be JSON.", 400);
  }

  const incomingRecords = sanitizeRecords(username, incoming);
  const path = feedPath(env, username);

  for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
    const current = await readFile(env, path);
    const currentRecords = current ? sanitizeRecords(username, current.json) : [];
    const before = new Set(currentRecords.map((record) => record.shortcode));
    const merged = mergeRecords(currentRecords, incomingRecords);
    const added = merged.filter((record) => !before.has(record.shortcode)).length;

    // Nothing new and the feed is already the same: skip the empty commit.
    if (current && added === 0 && JSON.stringify(merged) === JSON.stringify(currentRecords)) {
      return jsonResponse({ username, added: 0, total: merged.length }, 200);
    }

    const payload = {
      username,
      scraped_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
      count: merged.length,
      reels: merged,
    };

    if (await writeFile(env, path, payload, current?.sha)) {
      return jsonResponse({ username, added, total: merged.length }, 200);
    }
    // Someone else committed first; re-read and merge again.
  }

  return textResponse("Could not update the feed right now; try again.", 503);
}

function feedPath(env, username) {
  const dir = (env.FEED_DIR || "feeds").replace(/^\/+|\/+$/g, "");
  return `${dir}/${username.toLowerCase()}.json`;
}

function sharedUsers(env) {
  const configured = String(env.SHARED_USERS || "angelina.zhq");
  return new Set(
    configured
      .split(",")
      .map((name) => name.trim().toLowerCase())
      .filter(Boolean),
  );
}

function isShared(env, username) {
  return sharedUsers(env).has(username.toLowerCase());
}

function ghHeaders(env) {
  return {
    Authorization: `Bearer ${env.GITHUB_TOKEN}`,
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "sugarScraper-feed-worker",
  };
}

async function readFile(env, path) {
  const url = `https://api.github.com/repos/${env.GITHUB_REPO}/contents/${path}?ref=${encodeURIComponent(
    env.GITHUB_BRANCH,
  )}`;
  const response = await fetch(url, { headers: ghHeaders(env) });
  if (response.status === 404) {
    return null;
  }
  if (!response.ok) {
    throw new Error(`GitHub read failed: HTTP ${response.status}`);
  }
  const data = await response.json();
  const json = JSON.parse(fromBase64(data.content || ""));
  return { sha: data.sha, json };
}

async function writeFile(env, path, payload, sha) {
  const body = {
    message: `Update ${path} from sugarScraper`,
    content: toBase64(`${JSON.stringify(payload, null, 2)}\n`),
    branch: env.GITHUB_BRANCH,
  };
  if (sha) {
    body.sha = sha;
  }

  const url = `https://api.github.com/repos/${env.GITHUB_REPO}/contents/${path}`;
  const response = await fetch(url, {
    method: "PUT",
    headers: { ...ghHeaders(env), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  if (response.ok) {
    return true;
  }
  if (response.status === 409 || response.status === 422) {
    return false;
  }
  const detail = await response.text();
  throw new Error(`GitHub write failed: HTTP ${response.status} ${detail.slice(0, 200)}`);
}

function sanitizeRecords(username, payload) {
  const raw = payload && Array.isArray(payload.reels) ? payload.reels : [];
  const seen = new Set();
  const records = [];

  for (const record of raw.slice(0, MAX_REELS)) {
    if (!record || typeof record !== "object") {
      continue;
    }
    const code = String(record.shortcode || "");
    if (!SHORTCODE.test(code) || seen.has(code)) {
      continue;
    }
    seen.add(code);

    const kind = record.kind === "post" ? "post" : "reel";
    const segment = kind === "post" ? "p" : "reel";
    const clean = {
      shortcode: code,
      kind,
      url: `https://www.instagram.com/${username}/${segment}/${code}/`,
      taken_at: Number.isInteger(record.taken_at) ? record.taken_at : null,
      posted_at: typeof record.posted_at === "string" ? record.posted_at : null,
      estimated: Boolean(record.estimated),
    };
    if (
      typeof record.thumbnail_url === "string" &&
      record.thumbnail_url.startsWith("https://")
    ) {
      clean.thumbnail_url = record.thumbnail_url;
    }
    records.push(clean);
  }

  return records;
}

function mergeRecords(current, incoming) {
  const byCode = new Map();
  for (const record of current) {
    byCode.set(record.shortcode, { ...record });
  }

  for (const record of incoming) {
    const existing = byCode.get(record.shortcode);
    if (!existing) {
      byCode.set(record.shortcode, { ...record });
      continue;
    }
    const merged = { ...existing };
    for (const [key, value] of Object.entries(record)) {
      const empty = merged[key] === null || merged[key] === undefined || merged[key] === "";
      const hasValue = value !== null && value !== undefined && value !== "";
      if (empty && hasValue) {
        merged[key] = value;
      }
    }
    if (merged.taken_at == null && record.taken_at != null) {
      merged.taken_at = record.taken_at;
      merged.posted_at = record.posted_at;
      merged.estimated = record.estimated;
    } else if (merged.estimated && !record.estimated && record.taken_at != null) {
      // Prefer an exact date over a shortcode-estimated one.
      merged.taken_at = record.taken_at;
      merged.posted_at = record.posted_at;
      merged.estimated = false;
    }
    byCode.set(record.shortcode, merged);
  }

  const merged = [...byCode.values()];
  merged.sort((a, b) => {
    const aDated = Number.isInteger(a.taken_at);
    const bDated = Number.isInteger(b.taken_at);
    if (aDated && bDated) {
      return b.taken_at - a.taken_at;
    }
    if (aDated) {
      return -1;
    }
    if (bDated) {
      return 1;
    }
    return 0;
  });
  return merged;
}

function toBase64(text) {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  const chunk = 0x8000;
  for (let index = 0; index < bytes.length; index += chunk) {
    binary += String.fromCharCode(...bytes.subarray(index, index + chunk));
  }
  return btoa(binary);
}

function fromBase64(encoded) {
  const binary = atob(encoded.replace(/\s/g, ""));
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index++) {
    bytes[index] = binary.charCodeAt(index);
  }
  return new TextDecoder().decode(bytes);
}

function jsonResponse(data, status) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...CORS },
  });
}

function textResponse(text, status) {
  return new Response(text, {
    status,
    headers: { "Content-Type": "text/plain; charset=utf-8", ...CORS },
  });
}
