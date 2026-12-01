// Build a Soundprint profile from Spotify's extended streaming history, with the page's own
// profileFromExport (read out of site/index.html, so the two never drift), and print its share
// link (with the library sections of stats/data/profile.json, if present). Usage: TZ=<your zone> node stats/export_profile.mjs NAME DIR_OF_JSON_FILES
// Writes stats/data/profile-export.json and stats/data/share-link-export.txt.
import fs from "node:fs"; import path from "node:path"; import vm from "node:vm";
const here = path.dirname(new URL(import.meta.url).pathname);
const [name, dir] = process.argv.slice(2);
const html = fs.readFileSync(path.join(here, "site", "index.html"), "utf8");
const grab = re => { const m = html.match(re); if (!m) throw new Error("not found in index.html: " + re); return m[0]; };
const fnSrc = n => { let start = html.indexOf(`function ${n}(`); if (html.slice(start - 6, start) === "async ") start -= 6; let i = html.indexOf("{", start), d = 0;
  for (; i < html.length; i++) { if (html[i] === "{") d++; else if (html[i] === "}" && --d === 0) break; } return html.slice(start, i + 1); };
const src = [grab(/const dayKey = .*\n/), ...["topBy", "dropUnattended", "profileFromExport", "shareable", "pipe", "b64u", "encodeProfile"].map(fnSrc)].join("\n");
const ctx = vm.createContext({Blob, Response, CompressionStream, TextEncoder, btoa, structuredClone, Date, Math, Map, Set, Array, String, JSON});
vm.runInContext(src + "\nthis.api = {profileFromExport, shareable, encodeProfile};", ctx);
const rows = [];
for (const f of fs.readdirSync(dir).filter(f => /Streaming_History_Audio.*\.json$/.test(f)).sort()) {
  for (const r of JSON.parse(fs.readFileSync(path.join(dir, f), "utf8"))) {
    const a = r.master_metadata_album_artist_name, n = r.master_metadata_track_name;
    if (r.ts === undefined || !a || !n) continue;
    rows.push({t: Date.parse(r.ts), ms: r.ms_played || 0, a, n, sk: r.skipped === true || r.reason_end === "fwdbtn", sh: !!r.shuffle, ext: 1, rs: r.reason_start, pf: r.platform});
  }
}
rows.sort((x, y) => x.t - y.t);
const seen = new Set(), uniq = [];
for (const r of rows) { const k = Math.round(r.t / 60000) + "|" + r.n + "|" + r.a; if (!seen.has(k)) { seen.add(k); uniq.push(r); } }
const p = ctx.api.profileFromExport(uniq, name);
// One page: add the library sections (genres, release years, mainstream meter) from
// build_profile.py's API profile, when there is one.
const libPath = path.join(here, "data", "profile.json");
if (fs.existsSync(libPath)) {
  const lib = JSON.parse(fs.readFileSync(libPath, "utf8"));
  for (const k of ["genres", "eras", "popHist"]) if (lib[k]) p[k] = lib[k];
  for (const k of ["lib", "pop", "genres"]) if (lib.stats?.[k] != null) p.stats[k] = lib.stats[k];
}
const appUrl = process.env.STATS_APP_URL || "https://app.arizerner.com/soundprint/";
const link = appUrl + "#s=" + await ctx.api.encodeProfile(ctx.api.shareable(p));
fs.writeFileSync(path.join(here, "data", "profile-export.json"), JSON.stringify(p));
fs.writeFileSync(path.join(here, "data", "share-link-export.txt"), link + "\n");
console.log(`${uniq.length} plays, ${p.span[0]} to ${p.span[1]}; link ${link.length} chars`);
