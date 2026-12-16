#!/usr/bin/env python3
"""Log every Spotify play with where it came from, and report on it.

  python3 stats/playlog.py poll           # fetch new plays into stats/data/plays.jsonl
                                          # and rewrite taste/Plays.md
  python3 stats/playlog.py report [DAYS]  # print the report (default 7 days)
  python3 stats/playlog.py import-history ZIP|DIR
                                          # summarise Spotify's extended streaming history
                                          # (my_spotify_data.zip, or a folder of its
                                          # Streaming_History_Audio_*.json files) into
                                          # stats/data/history.json and taste/History.md

Spotify's recently-played endpoint keeps only the last 50 plays (a play counts after ~30 s),
so `poll` must run at least every couple of hours; a timer runs it hourly. Each play is
stored with its context (album, artist, playlist, Liked Songs) and classified when it is
logged, because playlist contents change later:

  picked     an album or artist you started, or Liked Songs
  playlist   one of your own playlists, and the track is in it
  inserted   played inside one of your playlists but not in it: smart shuffle or autoplay
  spotify    a Spotify-made playlist (Daily Mix, Daylist, DJ, radio...) or someone else's
  unknown    no context reported
"""
import collections, datetime, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "spotify-tool"))
import app  # noqa: E402

DATA = os.path.join(HERE, "data")
PLAYS = os.path.join(DATA, "plays.jsonl")
STATE = os.path.join(DATA, "playlog-state.json")
REPORT = os.path.join(app.ROOT, "taste", "Plays.md")
LABELS = {
    "picked": "Picked (album, artist, Liked Songs)",
    "playlist": "Your playlists",
    "inserted": "Smart shuffle / autoplay inserts",
    "spotify": "Spotify-made mixes and others' playlists",
    "unknown": "No context",
}
DELIBERATE = {"picked", "playlist"}


def get(path):
    r = app.api("GET", path)
    return r.status_code, (r.json() if r.status_code == 200 else None)


def load_state():
    if os.path.exists(STATE):
        with open(STATE) as f:
            return json.load(f)
    return {"after": None, "playlists": {}}


def playlist_info(pid, state):
    """{"name", "mine", "snapshot", "tracks": [uri...]} cached by snapshot; None if unreadable."""
    status, meta = get(f"/playlists/{pid}?fields=name,owner.id,snapshot_id")
    if status != 200:
        return None  # Spotify-made playlists answer 404 to third-party apps.
    cached = state["playlists"].get(pid)
    if cached and cached["snapshot"] == meta["snapshot_id"]:
        return cached
    if "me" not in state:
        state["me"] = get("/me")[1]["id"]
    mine = meta["owner"]["id"] == state["me"]
    tracks = [it["uri"] for it in app.fetch_playlist_items(pid)] if mine else []
    info = {"name": meta["name"], "mine": mine, "snapshot": meta["snapshot_id"],
            "tracks": tracks}
    state["playlists"][pid] = info
    return info


def ctx_uri(ctx):
    """A play context's URI without the "?sessionId=...&mode=enhanced" Spotify appends in
    smart-shuffle (seen from 2026-12-06), so playlist IDs parse and contexts compare."""
    uri = (ctx or {}).get("uri")
    return uri.split("?", 1)[0] if uri else uri


def classify(track_uri, ctx, state, seen):
    if not ctx:
        return "unknown", None
    kind, uri = ctx.get("type"), ctx_uri(ctx) or ""
    if kind in ("album", "artist", "collection"):
        return "picked", kind
    if kind != "playlist":
        return "unknown", kind
    pid = uri.rsplit(":", 1)[-1]
    if pid not in seen:
        seen[pid] = playlist_info(pid, state)
    info = seen[pid]
    if info is None or not info["mine"]:
        return "spotify", info["name"] if info else "Spotify-made"
    return ("playlist" if track_uri in info["tracks"] else "inserted"), info["name"]


def poll():
    os.makedirs(DATA, exist_ok=True)
    state = load_state()
    path = "/me/player/recently-played?limit=50"
    if state["after"]:
        path += f"&after={state['after']}"
    status, data = get(path)
    if status != 200:
        raise app.ToolError(f"recently-played: {status}")
    items = sorted(data.get("items", []), key=lambda p: p["played_at"])
    seen, new = {}, []
    for p in items:
        t = p.get("track") or {}
        if not t.get("uri"):
            continue
        source, where = classify(t["uri"], p.get("context"), state, seen)
        new.append({"played_at": p["played_at"], "uri": t["uri"], "name": t.get("name"),
                    "artists": [a["name"] for a in t.get("artists", [])],
                    "ms": t.get("duration_ms"),
                    "context": ctx_uri(p.get("context")),
                    "source": source, "where": where})
    if new:
        with open(PLAYS, "a") as f:
            for row in new:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    if data.get("cursors"):
        state["after"] = data["cursors"]["after"]
    with open(STATE + ".tmp", "w") as f:
        json.dump(state, f)
    os.replace(STATE + ".tmp", STATE)
    full = len(items) == 50 and state["after"]
    app._atomic_write(REPORT, report(30))
    print(f"{len(new)} new plays logged" + (" (a full page: some may have been missed)"
                                            if full else ""))


def load_plays(days):
    if not os.path.exists(PLAYS):
        return []
    cutoff = (datetime.datetime.now(datetime.timezone.utc)
              - datetime.timedelta(days=days)).isoformat()
    with open(PLAYS) as f:
        rows = [json.loads(l) for l in f if l.strip()]
    return [r for r in rows if r["played_at"] >= cutoff]


def line(r):
    return f"{', '.join(r['artists'])} - {r['name']}"


def report(days=7):
    plays = load_plays(days)
    today = datetime.date.today()
    out = ["# Plays by source", "",
           f"Generated {today} by `stats/playlog.py` from every play logged in the last "
           f"{days} days ({len(plays)} plays). Edits are overwritten.", "",
           "Where each play came from. **Picked** and **Your playlists** are deliberate "
           "choices; **inserts** and **Spotify-made** are the algorithm. Within your own "
           "playlists Spotify doesn't say whether a track was shuffled to or picked; "
           "**On repeat** (the same track again within a day) is the best hint of a pick."]
    if not plays:
        return "\n".join(out + ["", "Nothing logged yet."]) + "\n"
    by_src = collections.Counter(r["source"] for r in plays)
    mins = collections.Counter()
    for r in plays:
        mins[r["source"]] += (r["ms"] or 0) / 60000
    out += ["", "| Source | Plays | Share | Hours |", "|---|---|---|---|"]
    for src in LABELS:
        if by_src[src]:
            out.append(f"| {LABELS[src]} | {by_src[src]} | "
                       f"{100 * by_src[src] / len(plays):.0f}% | {mins[src] / 60:.1f} |")
    where = collections.Counter((r["source"], r["where"]) for r in plays if r["where"])
    out += ["", "## Where", ""]
    for (src, w), n in where.most_common(15):
        out.append(f"- {n}  {w} ({src})")

    # Replays: the same track twice within 24 h, in any deliberate context.
    last, replays = {}, collections.Counter()
    for r in sorted(plays, key=lambda r: r["played_at"]):
        t = datetime.datetime.fromisoformat(r["played_at"].replace("Z", "+00:00"))
        if r["uri"] in last and (t - last[r["uri"]]).total_seconds() < 86400:
            replays[line(r)] += 1
        last[r["uri"]] = t
    deliberate = collections.Counter(line(r) for r in plays if r["source"] in DELIBERATE)
    algo = collections.Counter(line(r) for r in plays if r["source"] not in DELIBERATE)
    index = app.TasteIndex.from_file()

    def saved(l):
        artist, title = l.split(" - ", 1)
        return index is not None and index.added(artist.split(", "), title) is not None
    for title, counter, mark in (
            ("Most played, deliberately", deliberate, False),
            ("On repeat (replayed within a day)", replays, False),
            ("Most played from the algorithm", algo, True)):
        out += ["", f"## {title}", ""]
        for l, n in counter.most_common(25):
            note = "" if not mark or saved(l) else "  *(not in the taste playlist)*"
            out.append(f"- {n}  {l}{note}")
        if not counter:
            out.append("- none")
    out += watch_section(days)
    return "\n".join(out) + "\n"


def watch_section(days):
    """Shuffle and skips, from playwatch.py's rows (only while it has been running)."""
    path = os.path.join(DATA, "playwatch.jsonl")
    if not os.path.exists(path):
        return []
    cutoff = (datetime.datetime.now(datetime.timezone.utc)
              - datetime.timedelta(days=days)).isoformat()
    with open(path) as f:
        rows = [json.loads(l) for l in f if l.strip()]
    rows = [r for r in rows if r["started"] >= cutoff]
    if not rows:
        return []
    state, seen = load_state(), {}
    by_src = collections.defaultdict(lambda: collections.Counter())
    skipped = collections.Counter()
    for r in rows:
        ctx = r.get("context") or ""
        kind = ctx.split(":")[1] if ctx.count(":") >= 2 else None
        src, _ = classify(r["uri"], {"type": kind, "uri": ctx} if kind else None, state, seen)
        c = by_src[src]
        c["plays"] += 1
        c["shuffle"] += bool(r.get("shuffle"))
        c["smart"] += bool(r.get("smart_shuffle"))
        c["skipped"] += bool(r.get("skipped"))
        if r.get("skipped"):
            skipped[line(r)] += 1
    out = ["", "## Shuffle and skips", "",
           f"From watching the player live ({len(rows)} tracks since it started). A skip is "
           "leaving a track before its last 10 seconds and before 80% of it.", "",
           "| Source | Tracks | Shuffle on | Smart shuffle | Skipped |", "|---|---|---|---|---|"]
    for src in LABELS:
        c = by_src.get(src)
        if c:
            n = c["plays"]
            out.append(f"| {LABELS[src]} | {n} | {100 * c['shuffle'] / n:.0f}% | "
                       f"{100 * c['smart'] / n:.0f}% | {100 * c['skipped'] / n:.0f}% |")
    out += ["", "### Most skipped", ""]
    out += [f"- {n}  {l}" for l, n in skipped.most_common(15)] or ["- none"]
    return out


HISTORY = os.path.join(DATA, "history.json")
HISTORY_REPORT = os.path.join(app.ROOT, "taste", "History.md")
DELIBERATE_STARTS = {"clickrow", "playbtn", "backbtn"}  # chosen, not just next in line


def import_history(folder):
    """Per-track lifetime stats from Spotify's extended streaming history export.

    A listen is a play that ran to its end (reason_end trackdone); a skip is one ended by the
    next button inside its first minute, or flagged skipped; a deliberate start is one the
    user picked (clicked the row, pressed play, or went back to replay it)."""
    import fnmatch, glob, zipfile
    pattern = "Streaming_History_Audio_*.json"
    if zipfile.is_zipfile(folder):
        z = zipfile.ZipFile(folder)
        files = sorted(n for n in z.namelist() if fnmatch.fnmatch(os.path.basename(n), pattern))
        read = z.read
    else:
        files = sorted(glob.glob(os.path.join(folder, "**", pattern), recursive=True))
        def read(fn):
            with open(fn, "rb") as f:
                return f.read()
    if not files:
        raise app.ToolError(f"No {pattern} files in {folder}")
    rows = []
    for fn in files:
        rows += [r for r in json.loads(read(fn)) if r.get("spotify_track_uri")
                 and r.get("master_metadata_track_name") and not r.get("incognito_mode")]
    rows = drop_unattended(rows)
    end = max(datetime.datetime.fromisoformat(r["ts"].replace("Z", "+00:00")) for r in rows)
    tracks = {}
    for r in sorted(rows, key=lambda r: r["ts"]):
        artist, title = r["master_metadata_album_artist_name"] or "", r["master_metadata_track_name"]
        key = "\t".join(app._mix_key([artist], title))
        t = tracks.setdefault(key, {"line": f"{artist} - {title}", "uri": r["spotify_track_uri"],
                                    "listens": 0, "skips": 0, "deliberate": 0, "replays": 0,
                                    "life": 0.0, "listens_90": 0, "skips_90": 0,
                                    "deliberate_90": 0, "first": r["ts"][:10]})
        when = datetime.datetime.fromisoformat(r["ts"].replace("Z", "+00:00"))
        age = (end - when).days
        recent = age <= 90
        listened = r.get("reason_end") == "trackdone"
        skipped = bool(r.get("skipped")) or (r.get("reason_end") == "fwdbtn"
                                              and (r.get("ms_played") or 0) < 60000)
        chosen = r.get("reason_start") in DELIBERATE_STARTS
        if listened:
            t["listens"] += 1
            t["life"] += 0.5 ** (age / 365)
            t["listens_90"] += recent
        if skipped:
            t["skips"] += 1
            t["skips_90"] += recent
        if chosen:
            t["deliberate"] += 1
            t["deliberate_90"] += recent
            t["replays"] += r.get("reason_start") == "backbtn"
        t["last"] = r["ts"][:10]
    for t in tracks.values():
        t["life"] = round(t["life"], 3)
    out = {"imported": datetime.date.today().isoformat(), "first": min(r["ts"] for r in rows)[:10],
           "last": end.date().isoformat(), "plays": len(rows), "tracks": tracks}
    os.makedirs(DATA, exist_ok=True)
    app._atomic_write(HISTORY, json.dumps(out, separators=(",", ":")) + "\n")
    app._atomic_write(HISTORY_REPORT, history_report(out))
    print(f"Imported {len(rows)} plays of {len(tracks)} tracks, {out['first']} to {out['last']}, "
          f"from {len(files)} files: {HISTORY} and {HISTORY_REPORT}")


def drop_unattended(rows):
    """Leave out autoplay on one device that nobody touched for over 12 hours (a forgotten tab,
    a guest): not the user's listening. Overnight sleep music runs 9-10 hours. Same rule as the
    Soundprint page's dropUnattended."""
    def t(r):
        return datetime.datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).timestamp()
    rows = sorted(rows, key=lambda r: r["ts"])
    out, run = [], []
    def flush():
        if run and t(run[-1]) - t(run[0]) <= 12 * 3600:
            out.extend(run)
        elif run:
            print(f"Left out {len(run)} unattended plays, {run[0]['ts'][:16]} to {run[-1]['ts'][:16]} "
                  f"on {run[0].get('platform')}")
    for r in rows:
        if (run and r.get("reason_start") == "trackdone" and r.get("platform") == run[-1].get("platform")
                and t(r) - (r.get("ms_played") or 0) / 1000 - t(run[-1]) < 600):
            run.append(r)
        else:
            flush()
            run = [r]
    flush()
    return out


def history_report(h):
    ts = list(h["tracks"].values())
    artists = collections.defaultdict(lambda: collections.Counter())
    for t in ts:
        a = t["line"].split(" - ", 1)[0]
        artists[a]["listens"] += t["listens"]
        artists[a]["life"] += t["life"]
    def tline(t):
        return f"- {t['line']}  ({t['listens']} listens, {t['skips']} skips, last {t['last']})"
    out = ["# Lifetime listening", "",
           f"From Spotify's extended streaming history, {h['first']} to {h['last']} "
           f"({h['plays']} plays; imported {h['imported']}). Rebuilt by "
           "`stats/playlog.py import-history`. A listen ran to the end; a skip was the next "
           "button inside the first minute. Weighted lists count a listen half as much per "
           "year back.", "",
           "## Most played now (weighted to recent years)", ""]
    out += [tline(t) for t in sorted(ts, key=lambda t: -t["life"])[:60]]
    out += ["", "## Most played ever", ""]
    out += [tline(t) for t in sorted(ts, key=lambda t: -t["listens"])[:40]]
    out += ["", "## Top artists (weighted to recent years)", ""]
    out += [f"- {a}  ({c['listens']} listens)" for a, c in
            sorted(artists.items(), key=lambda kv: -kv[1]["life"])[:50]]
    out += ["", "## Picked again and again (last 90 days)", ""]
    out += [f"- {t['line']}  ({t['deliberate_90']} times picked)"
            for t in sorted(ts, key=lambda t: -t["deliberate_90"])[:30] if t["deliberate_90"] > 1]
    out += ["", "## Most skipped (5+ plays)", ""]
    out += [f"- {t['line']}  ({t['skips']} of {t['skips'] + t['listens']})"
            for t in sorted((t for t in ts if t["skips"] + t["listens"] >= 5),
                            key=lambda t: -t["skips"] / (t["skips"] + t["listens"]))[:30]]
    return "\n".join(out) + "\n"


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    try:
        if cmd == "poll":
            poll()
        elif cmd == "import-history" and len(sys.argv) > 2:
            import_history(sys.argv[2])
        elif cmd == "report":
            print(report(int(sys.argv[2]) if len(sys.argv) > 2 else 7))
        else:
            print(__doc__)
            sys.exit(2)
    except (app.ToolError, app.requests.RequestException) as e:
        print(f"playlog: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
