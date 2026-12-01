// Saves a shared Soundprint and returns a short id. Optional: without this server
// (opened as a local file, or hosted as static files) Share falls back to a link
// that carries the whole profile in its hash.
// Needs a Vercel Blob store (BLOB_READ_WRITE_TOKEN). Stored: only the encoded
// profile the page shares, under a hash of its own content.
import { put, head } from "@vercel/blob";
import { createHash } from "node:crypto";
import { inflateRawSync } from "node:zlib";

const MAX = 24000;            // encoded characters; a full profile is ~7k
const PER_HOUR = 30;          // saves per IP per hour (per instance, best effort)
const seen = new Map();

function limited(ip) {
  const now = Date.now(), t = (seen.get(ip) || []).filter(x => now - x < 3600e3);
  t.push(now); seen.set(ip, t);
  if (seen.size > 5000) seen.clear();
  return t.length > PER_HOUR;
}

function valid(s) {
  if (typeof s !== "string" || !s.length || s.length > MAX || !/^[A-Za-z0-9_-]+$/.test(s)) return false;
  try {
    const raw = inflateRawSync(Buffer.from(s, "base64url"), { maxOutputLength: 400000 });
    const p = JSON.parse(raw.toString("utf8"));
    return p && typeof p === "object" && !Array.isArray(p) && typeof p.name === "string";
  } catch { return false; }
}

export default async function handler(req, res) {
  if (req.method !== "POST") { res.setHeader("Allow", "POST"); return res.status(405).json({ error: "POST only" }); }
  const ip = String(req.headers["x-forwarded-for"] || "").split(",")[0].trim() || "?";
  if (limited(ip)) return res.status(429).json({ error: "Too many shares; try again later." });
  const s = req.body && req.body.s;
  if (!valid(s)) return res.status(400).json({ error: "Not a Soundprint." });
  const id = createHash("sha256").update(s).digest("base64url").replace(/[-_]/g, "").slice(0, 10);
  const path = `s/${id}.txt`;
  try { await head(path); }
  catch {
    await put(path, s, { access: "public", addRandomSuffix: false, allowOverwrite: true, contentType: "text/plain" });
  }
  res.status(200).json({ id });
}
