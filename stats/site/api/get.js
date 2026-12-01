// Returns a saved Soundprint (the encoded profile) by its short id.
import { head } from "@vercel/blob";

export default async function handler(req, res) {
  const id = String(req.query.id || "");
  if (!/^[A-Za-z0-9]{6,16}$/.test(id)) return res.status(400).send("bad id");
  let meta;
  try { meta = await head(`s/${id}.txt`); } catch { return res.status(404).send("not found"); }
  const r = await fetch(meta.url);
  if (!r.ok) return res.status(502).send("store error");
  res.setHeader("Content-Type", "text/plain; charset=utf-8");
  res.setHeader("Cache-Control", "public, max-age=3600, s-maxage=31536000, immutable");
  res.status(200).send(await r.text());
}
