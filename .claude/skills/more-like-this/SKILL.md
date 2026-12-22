---
name: more-like-this
description: Build a playlist of "more like this song" from a Spotify track link the user shares, when Spotify radio or earlier attempts missed. Use for "more like this", "this sound", "hone in on this song".
---

# More like this song

You can't hear the track (Spotify audio-features 403s; YouTube and SoundCloud block yt-dlp).
Last.fm `similar`/`tag` fail too ("Pro Required", since 2026-12). So triangulate:

1. **Identify it:** `python3 -c "import app; print(app.api('GET','/tracks/<ID>').json())"` from `spotify-tool/`
   (`api()` returns a Response; call `.json()`). Then `app.py artist "<Artist>"`.
2. **Ask for, or use, the user's words for the sound.** One phrase from the user (say, "energetic and dripping
   with desire") beats any guess about genre. Name the feeling in BRIEF.md's Vibe.
3. **Find what already hits:** grep `taste/Tracks.txt` for famous songs in that feeling. The saved ones are
   the target; the unsaved famous neighbours are strong picks.
4. **Find what missed:** `taste/Hits.md` for earlier playlists built on the same seed ("Not picked up"), and
   `stats/data/plays.jsonl` for `source == "spotify"` runs right before the user went back to the song: that is
   the radio the user called off. Avoid both lanes.
5. **Mine the user's current repeat plays** (`taste/Listening.md` 4-week tracks, top of `Tracks.txt`) and pull
   real titles with `app.py artist "X" --top`, dropping lines marked `[in taste playlist]`.
6. Keep it tight (~30 songs), seed first, `new` / `check` / `push` as usual, and ask the user which tracks land.
