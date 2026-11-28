#!/usr/bin/env python3
"""Log every Spotify play with where it came from, and report on it.

  python3 stats/playlog.py poll           # fetch new plays into stats/data/plays.jsonl
                                          # and rewrite taste/Plays.md
  python3 stats/playlog.py report [DAYS]  # print the report (default 7 days)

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


def classify(track_uri, ctx, state, seen):
    if not ctx:
        return "unknown", None
    kind, uri = ctx.get("type"), ctx.get("uri") or ""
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
                    "context": (p.get("context") or {}).get("uri"),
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


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    try:
        if cmd == "poll":
            poll()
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
