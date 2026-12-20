# tube (the app)

Python 3, standard library only. Run with `python3 -m tube <config.json>`; the systemd unit is in
`deploy/tube.service`.

## How it behaves

- **Clips** are converted on the Pi to 800×600 H.264, one at a time, and the original is deleted. Files already
  H.264 at 800×600, ≤30 fps, 8-bit and progressive are copied in seconds instead; if a copied clip won't play,
  it's converted (once).
- **Playback:** *Sequential* (list order), *Random* (never the same clip twice in a row) or *One* (repeat).
  *Repeats* and *Time limit* decide when to move on, whichever comes first; the time limit counts from when
  the picture appears.
- **Effects:** *One*, *Sequential* or *Random* (every 2–20 s by default). *Sequential* and *Random* only use
  ticked effects (Playback tab). The knob steps through its positions (`knob.effects`, Settings → Knob) and
  switches to *One*.
- **Switching on** (schedule, button or knob) resets clips and effects to the modes in Settings → Switching on
  (by default *Sequential* clips with no limits, *Random* effects); the chosen effect, knob position, ticks and
  settings are kept. The reset can be turned off.
- **TV touches:** static between clips, the effect's name after a knob turn, and a VCR clock on the wall
  clock's marks (every 5 minutes for 10 s by default; 12- or 24-hour). All in Settings → TV effects.
- **YouTube** links download (≤480p) and convert the first time they play, then play from a cache (5 GB on the
  first drive, least recently played removed first).
- **Storage:** new clips go on the first drive with room, keeping its reserve free. A drive with a
  `mount_point` is skipped while it's unplugged.
- **Schedule:** per-day on and off times; an off time earlier than the on time means after midnight. Turning the
  screen on or off by hand lasts until the next scheduled time. It waits for the clock to sync.
- **Power cuts:** interrupted conversions are marked failed on the next start and leftovers removed.

## Modules

| Module | Role |
|---|---|
| `__main__.py` | Wires everything up and serves the panel. |
| `server.py` | HTTP + JSON API, sign-in, LAN-only check. |
| `controller.py` | What's on screen: choosing and loading clips, limits, sleep and wake, knob, VCR clock. |
| `effects.py` | The effect catalog (names, groups, knob order) and the One/Sequential/Random engine. |
| `player.py` | Runs `tube-render` and talks to it over its socket; `MockPlayer` for tests. |
| `library.py` | Uploads, the conversion queue, YouTube clips, deletion. |
| `media.py` | ffprobe/ffmpeg: probing, converting or copying, thumbnails. |
| `youtube.py` | yt-dlp: info, download, the cache. |
| `jobs.py` | One-at-a-time job queue. |
| `storage.py` | Drives, free space and reservations. |
| `store.py` | Clips and state in `db.json`. |
| `schedule.py` | The weekly schedule. |
| `settings.py` | What the Settings tab can change, and validation. |
| `config.py` | Defaults and loading. |
| `knob.py` | Reads the rotary encoder (Linux input events). |
| `diagnose.py` | Measures every effect's switch time, fps and drops on the running Pi. |
| `web/` | The panel: one page, no build step. |

## Configuration

`/etc/tube/config.json` (see `config.example.json`) over the defaults in `config.py`. The Settings tab saves its
changes to `data_dir/settings.json`, layered on top; the config file itself is never rewritten. Settings that
run commands (display commands, program paths, ffmpeg arguments) can only be changed in the panel when the config
file has `"allow_advanced_settings": true`.

## API

JSON. Sign in first; send `X-Requested-With: tube` on everything but GET. At most
`max_devices` (2) signed-in devices at once; others get 409 until one has been quiet for 30 s.

```
POST   /api/login {password}                 POST /api/password {current, new}    POST /api/restart
GET    /api/state | status | clips | storage | jobs
POST   /api/uploads/check {name, size}       PUT  /api/uploads/<id> (raw body)     DELETE /api/uploads/<id>
POST   /api/clips/youtube {url}              PUT  /api/clips/order {ids}           PUT /api/clips/selection {selected}
PATCH  /api/clips/<id> {name?, selected?}    DELETE /api/clips/<id>                POST /api/clips/<id>/play
GET    /api/clips/<id>/thumb                 DELETE /api/jobs                      (cancel all uploads and conversions)
GET|PUT /api/playback {mode: one|sequential|random, loops, max_seconds}           POST /api/playback/skip
GET|PUT /api/effects {mode: fixed|sequential|random, effect_id, randomizer}       POST /api/knob/next|prev
GET|PUT /api/schedule {all?, days?}          GET|PUT /api/settings {changes}       DELETE /api/settings/<key>
POST   /api/power {state: sleep|wake}        POST /api/screen/preview {zoom?, stretch?, x?, y?, corner?}
```

Errors: `{"error": {"code": "no_space", "message": "…"}}`.

## Tests

`python3 tests/smoke.py` runs the real server, ffmpeg and a fake yt-dlp against a mock player (Linux only). On
the Pi it takes about 15 minutes; put its scratch files on the USB drive (`TMPDIR=/mnt/usb/dev`), since `/tmp`
is in RAM.
