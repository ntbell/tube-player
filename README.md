# tube

A looping video player for a Raspberry Pi Zero W with a 4:3 screen and a rotary knob, run from a web panel at
**http://tube.local**. Clips play silently with 53 live GPU effects at 30 fps (about 12% CPU).

- **`tube/`** (Python, standard library only): web panel, clip library, conversions, YouTube, schedule, knob.
- **`render/`** (Rust): `tube-render`, the video player. Hardware decode, frames go to the GPU without copies, one
  shader pass per effect. Replaces mpv, which can't run effects on the Zero's GPU and used about 80% CPU.

## The panel

| Tab | What's there |
|---|---|
| **Clips** | Upload videos or GIFs, add YouTube links, tick which clips are in the rotation, reorder, rename, delete, storage. Tap a picture to play it now. |
| **Playback** | How clips play and how effects change: each is **One**, **Sequential** or **Random**. All 53 effects in groups, and the on-screen knob. |
| **Settings** | Screen schedule, all useful config values, password, restart. |

Works on phones (Safari, Chrome) and desktops. Dark theme, no web fonts or images, so the Pi serves one page once.

## How it behaves

- **Clips:** everything is converted on the Pi to 800×600 H.264 (one at a time; the original is deleted).
  Files that are already H.264 at exactly 800×600, ≤30 fps, 8-bit and progressive are copied in a few
  seconds instead, with no quality loss (Settings → Conversion → "Skip converting clips that are already ready").
  If a copied clip ever fails to play, it's converted automatically (once).
  - *Sequential* (default) plays the rotation in list order.
  - *Random* never plays the same clip twice in a row.
  - *One* repeats the current clip.
  - *Repeats* and *Time limit* decide when to move on: whichever comes first.
- **Effects:** *One*, *Sequential* (list order) or *Random* (default, every 2–20 s). "None" counts as an effect.
- **Every switch-on starts fresh:** when the screen turns on (by schedule, button or knob), clips go back to
  *Sequential* with no limits and effects to *Random* every 2–20 s. The chosen effect, knob position, clips,
  schedule and settings are kept.
- **YouTube:** downloaded (≤480p) and converted the first time it plays, which takes about 3× the clip's length on a
  Zero. After that it plays from the cache: 5 GB on the first drive, oldest removed first.
- **Storage:** new clips go on the first drive with room (USB, then SD), keeping each drive's reserve free.
  A drive with a `mount_point` is skipped while it's unplugged.
- **Like a real TV** (Settings → TV effects): switching off squeezes the picture into a fading dot and
  cuts the video signal (most screens then turn their backlight off); switching on opens the picture up
  from a line. A burst of static plays between clips and when the knob turns, with a green "CH 03". A VCR-style clock shows the time at the bottom left for 10 seconds every five minutes.
- **Fit to the glass** (Settings → Fit to the glass): size, width, position and corner rounding, so the
  picture lines up with the tube's opening. The TV shows each slider as you drag it.
- **Schedule:** the screen turns on and off at set times per day. An off time earlier than the on time means after
  midnight. Default: on at 8 PM, off at 9 PM Mon–Thu and midnight Fri–Sun. Turning the screen on or off by hand
  lasts until the next scheduled time. The schedule waits for the clock to sync.
- **Security:** LAN only, one shared password, sign-in lasts 30 days. Settings that run commands on the Pi stay
  locked unless the config has `"allow_advanced_settings": true`.
- **Settings** are saved to `/var/lib/tube/settings.json` over the config file, which is never rewritten.
- **Power cuts:** the SD card is read-only (`tools/pi-readonly.sh`), so pulling the plug can't damage it;
  tube's data lives on the USB drive, and tube needs the drive to start. Interrupted conversions are
  marked failed on boot, and leftovers are removed.
- **Boot:** no splash, boot text or login prompt on the screen; it stays black until the first clip.

## Effects

| Group | Effects (knob position) |
|---|---|
| Retro TV | Curved CRT (2), CRT scanlines (9), VHS tape (11), Security camera, Signal loss, Film grain, Vintage |
| Bad reception | Vertical roll, Antenna ghosting, RF interference, Weak signal, Composite bleed, Interlace, Phosphor afterglow, Picture breathing |
| Retro computer | Game Boy (6), CGA colours, Teletext, ASCII terminal (12), LED sign, Handheld LCD, Pixelate, Posterize (10) |
| Glitch & motion | Glitch (3), Datamosh (13), Trails (4), Motion heat, Chromatic aberration |
| Vision | Thermal camera (7), Night vision (8), Infrared film, Neon edges (5), Oscilloscope, Hologram |
| Colour & print | Halftone, Duotone, Black & white, Sepia, Color shift, Invert, High contrast, Vivid, Bright, Vignette |
| Warp | Kaleidoscope, Psychedelic, Swirl, Ripple, Fisheye |
| Flip | Mirror, Flip, Rotate 180° |

None is knob position 1. Each effect is `render/shaders/<id>.frag` (GLSL ES 1.00, defines `vec4 effect(vec2 uv)`).
- **Inputs:** `src(uv)` reads the video; `u_time`, `u_frame`, `u_rand` and `u_size` give time, frame count, a random
  number and the picture size.
- **Feedback:** a file starting with `//! feedback` also gets `prev(uv)`, its own previous output.
- **Catalog:** names, groups and the knob order live in `tube/effects.py`.

GPU time per frame at 800×600 is 5–14 ms out of a 33 ms budget, and none drops frames. Measure with `--bench`.

## Install on the Pi (Raspberry Pi OS Lite, 32-bit)

```sh
sudo apt install -y ffmpeg avahi-daemon python3
sudo curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o /usr/local/bin/yt-dlp
sudo chmod a+rx /usr/local/bin/yt-dlp                        # pi-usb-extras.sh later moves it to USB
sudo hostnamectl set-hostname tube                           # reachable as tube.local
sudo raspi-config nonint do_change_timezone <Region/City>   # your timezone: the schedule uses it
sudo useradd --system --create-home --home-dir /var/lib/tube tube
sudo mkdir -p /opt/tube /etc/tube
sudo cp config.example.json /etc/tube/config.json && sudoedit /etc/tube/config.json   # set "password"
sudo cp deploy/tube.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable tube
sudo bash tools/pi-dev-access.sh                             # lets your user deploy and restart tube
```

Then deploy the app from your computer (next section) and open http://tube.local.

**USB drive** (ext4): add
`UUID=<uuid>  /mnt/usb  ext4  defaults,noatime,nofail,x-systemd.device-timeout=60s  0  2` to `/etc/fstab`. Then:

```sh
sudo mount /mnt/usb && sudo mkdir /mnt/usb/tube && sudo chown tube: /mnt/usb/tube
```

**Clean boot** (nothing but black until the first clip): in `/boot/firmware/cmdline.txt` change `console=tty1`
to `console=tty3` and add `quiet loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0
systemd.show_status=false rd.udev.log_level=3`; add `disable_splash=1` to `config.txt`; then
`sudo systemctl disable getty@tty1` (no login prompt on the screen; SSH still works).

**Read-only SD card** (last, once everything works): `sudo bash tools/pi-readonly.sh && sudo reboot`. After
that, changes outside the USB drive vanish on reboot, except deploys (they save themselves to the card and
reboot). Then `sudo bash tools/pi-usb-extras.sh && sudo reboot` moves yt-dlp to the USB drive (it updates
itself weekly) and keeps the system logs there (at most 50 MB), so both survive reboots.

**Knob:** add `dtoverlay=rotary-encoder,pin_a=17,pin_b=27,relative_axis=1,steps-per-period=2` to
`/boot/firmware/config.txt` and reboot. Then set the device (`ls /dev/input/by-path/`) and enable it in Settings.

## Develop and deploy (from Windows)

```powershell
. .\tools\env.ps1          # Rust + zig on PATH (rustup, zig via Scoop; cargo-zigbuild via pipx)
.\tools\deploy.ps1         # cross-compile for ARMv6, copy renderer + shaders + app to /opt/tube, restart
.\tools\deploy.ps1 -NoBuild   # Python, panel or shader changes only
```

The deploy keeps the previous version on the Pi as `/opt/tube/tube.prev` and `bin/tube-render.prev`.

- **Run locally:** `TUBE_CONFIG=config.dev.json python3 -m tube` serves http://localhost:8080 (password `dev`)
  with a mock player.
- **Tests:** `python3 tests/smoke.py`, 192 end-to-end checks (Linux only; about 15 minutes on the Pi). On the
  Pi, put its scratch files on the USB drive, because `/tmp` and (read-only card) `/var/tmp` live in RAM:
  `sudo install -d -o $USER /mnt/usb/dev && TMPDIR=/mnt/usb/dev python3 tests/smoke.py`.
- **Renderer by hand** (stop tube first, it owns the screen):
  - `tube-render --play clip.mp4 --effect vhs` plays one clip with one effect.
  - `--bench 3` times every effect.
  - `--list-modes` lists the screen's modes; `--format nv12|yu12|rgba` picks the decoder output (default rgba).
- **Logs:** `journalctl -u tube` (`-b -1` for the boot before; they're kept on the USB drive).
- **Diagnostics:** as the tube user, run `python3 -m tube.diagnose /etc/tube/config.json` for fps and drops.

## Known limits

- **Screen off:** tube-render cuts the video signal itself. If your screen shows "No signal" instead of going
  dark, set the display commands to something that switches it (a relay, for example; unlock advanced
  settings first).
- **Hardware H.264 encode (`h264_v4l2m2m`):** if conversions fail, use
  `["-c:v","libx264","-preset","ultrafast","-crf","28"]`.

## API (JSON; send `X-Requested-With: tube` on non-GET)

    POST /api/login {password}            GET  /api/state | /api/status | /api/clips | /api/storage | /api/jobs
    POST /api/uploads/check {name,size}   PUT  /api/uploads/<id> (raw body)   DELETE /api/uploads/<id>
    POST /api/clips/youtube {url}         PUT  /api/clips/order {ids}         PUT /api/clips/selection {selected}
    PATCH /api/clips/<id> {name?, selected?}   DELETE /api/clips/<id>   POST /api/clips/<id>/play
    GET/PUT /api/playback {mode: one|sequential|random, loops, max_seconds}   POST /api/playback/skip
    GET/PUT /api/effects {mode: fixed|sequential|random, effect_id, randomizer}   POST /api/knob/next|prev
    GET/PUT /api/schedule {all?, days?}   GET/PUT /api/settings {changes}   DELETE /api/settings/<key>
    POST /api/password {current,new}      POST /api/restart   POST /api/power {state: sleep|wake}
    DELETE /api/jobs                      (cancel every waiting or running upload and conversion)

Errors look like `{"error": {"code": "no_space", "message": "…"}}`.
