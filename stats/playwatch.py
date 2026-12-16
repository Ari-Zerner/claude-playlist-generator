#!/usr/bin/env python3
"""Watch Spotify's player for shuffle state and skips, which recently-played doesn't report.

  python3 stats/playwatch.py [SECONDS]   # watch for up to SECONDS (default 290), then exit

A timer starts it every 5 minutes. With nothing playing it exits at once; while something
plays it checks every 15 s. Each track it sees playing becomes one row in
stats/data/playwatch.jsonl: when it started, its context, shuffle / smart shuffle / repeat,
how far it got and whether it was skipped (left before the last 10 s and before 80%).
The last track still playing is kept in stats/data/playwatch-current.json between runs.
playlog.py joins these rows to its plays by track and time.
"""
import datetime, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "spotify-tool"))
import app  # noqa: E402

DATA = os.path.join(HERE, "data")
LOG = os.path.join(DATA, "playwatch.jsonl")
CURRENT = os.path.join(DATA, "playwatch-current.json")
INTERVAL = 15


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def player():
    r = app.api("GET", "/me/player")
    if r.status_code == 204 or not r.text.strip():
        return None
    if r.status_code != 200:
        raise app.ToolError(f"/me/player: {r.status_code} {r.text[:200]}")
    return r.json()


def snapshot(p):
    t = p.get("item") or {}
    if p.get("currently_playing_type") != "track" or not t.get("uri"):
        return None
    return {"uri": t["uri"], "name": t.get("name"),
            "artists": [a["name"] for a in t.get("artists", [])],
            "ms": t.get("duration_ms"), "progress": p.get("progress_ms") or 0,
            "playing": p.get("is_playing", False),
            "context": ((p.get("context") or {}).get("uri") or "").split("?", 1)[0] or None,
            "shuffle": p.get("shuffle_state"), "smart_shuffle": p.get("smart_shuffle"),
            "repeat": p.get("repeat_state"),
            "device": (p.get("device") or {}).get("type")}


def finish(cur, next_uri=None):
    """Write the finished track's row."""
    ms, got = cur.get("ms") or 0, cur.get("progress") or 0
    skipped = bool(ms) and got < ms - 10000 and got < 0.8 * ms and next_uri is not None
    row = {k: cur[k] for k in ("started", "uri", "name", "artists", "ms", "context",
                               "shuffle", "smart_shuffle", "repeat", "device")}
    row.update(progress=got, skipped=skipped, ended=now_iso())
    with open(LOG, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def save_current(cur):
    if cur is None:
        if os.path.exists(CURRENT):
            os.remove(CURRENT)
        return
    with open(CURRENT + ".tmp", "w") as f:
        json.dump(cur, f)
    os.replace(CURRENT + ".tmp", CURRENT)


def watch(seconds):
    os.makedirs(DATA, exist_ok=True)
    cur = None
    if os.path.exists(CURRENT):
        with open(CURRENT) as f:
            cur = json.load(f)
    deadline = time.time() + seconds
    while True:
        p = player()
        snap = snapshot(p) if p else None
        if snap is None:
            if cur is not None and time.time() - cur.get("seen", 0) > 600:
                finish(cur)  # Stopped long ago: close the last track without calling it a skip.
                cur = None
            save_current(cur)
            return
        if cur is None or snap["uri"] != cur["uri"] or snap["progress"] < cur["progress"] - 5000:
            if cur is not None:
                finish(cur, snap["uri"])
            cur = {**snap, "started": now_iso()}
        else:
            cur.update(snap)  # same track: keep its start, take the latest progress and flags
        cur["seen"] = time.time()
        save_current(cur)
        if not snap["playing"] or time.time() + INTERVAL > deadline:
            return
        time.sleep(INTERVAL)


def main():
    try:
        watch(int(sys.argv[1]) if len(sys.argv) > 1 else 290)
    except (app.ToolError, app.requests.RequestException) as e:
        print(f"playwatch: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
