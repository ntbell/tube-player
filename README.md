# tube

A tiny video player for a Raspberry Pi Zero W with a 4:3 screen and a rotary-encoder knob, plus a
web control panel at **http://tube.local**. Standard-library Python only: no pip dependencies.

- **Knob:** steps through 13 live effects. It controls effects only, not clips.
- **Clips** loop on screen with no audio, in Sequential, Random or One mode.
- **Panel (phone or desktop), three tabs:**
  - **Prepare:** upload clips (batch, progress, cancel), paste YouTube links, tick which clips play,
    reorder / rename / delete, storage usage.
  - **Playback:** clip playback mode, effects and the effect randomizer.
  - **Settings:** a sleep/wake time for each day of the week, and every config value.
  - The header (with the **Sleep screen** button) shows on every tab.
- Everything is converted to 800×600 H.264 MP4 on the Pi (one conversion at a time, original deleted).
- LAN only (requests from non-private addresses are refused) and behind one shared password.

## Try it on your desktop first

Needs Python 3.9+ and `ffmpeg`/`ffprobe` on the PATH. The mock player just logs what the screen would do.

    TUBE_CONFIG=config.dev.json python3 -m tube        # http://localhost:8080  password: dev
    python3 tests/smoke.py                              # end-to-end self-test (147 checks)

## Install on the Pi (Raspberry Pi OS Lite, 32-bit)

**1. Get the project onto the Pi.** In a *new terminal tab on your own computer* (not the Pi's session), from the
folder holding the zip (e.g. `cd Downloads`):

    scp tube-player.zip YOUR_USER@tube.local:~

**2. On the Pi** (every command below is run from inside the unzipped folder):

    sudo apt install -y unzip mpv ffmpeg avahi-daemon python3
    unzip -o tube-player.zip
    cd tube-player

    sudo curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o /usr/local/bin/yt-dlp
    sudo chmod a+rx /usr/local/bin/yt-dlp            # update later with: sudo yt-dlp -U
    sudo hostnamectl set-hostname tube               # reachable as tube.local via avahi
    sudo raspi-config nonint do_change_timezone <Region/City>   # use YOUR timezone (list: timedatectl list-timezones)

    sudo useradd --system --create-home --home-dir /var/lib/tube tube || true
    sudo mkdir -p /opt/tube /etc/tube
    sudo cp -r tube /opt/tube/
    sudo cp config.example.json /etc/tube/config.json
    sudo cp deploy/tube.service /etc/systemd/system/
    sudoedit /etc/tube/config.json                    # change "password" (Ctrl+O, Enter to save; Ctrl+X to exit)
    sudo systemctl daemon-reload
    sudo systemctl enable --now tube
    journalctl -u tube -f                             # Ctrl+C to stop watching

Then open **http://tube.local** (or the Pi's IP from `hostname -I`) in a browser. The timezone matters because
the sleep/wake schedule uses the Pi's clock.

USB storage: mount it at `/mnt/usb` (add `nofail` in `/etc/fstab`), then
`sudo mkdir /mnt/usb/tube && sudo chown tube: /mnt/usb/tube`. The USB entry has `mount_point`, so if
the drive is missing the app skips it instead of silently filling the SD card.

## The knob

Add to `/boot/firmware/config.txt` (older images: `/boot/config.txt`) and reboot:

    dtoverlay=rotary-encoder,pin_a=17,pin_b=27,relative_axis=1,steps-per-period=2

(`steps-per-period` is 1, 2 or 4 depending on your encoder; pick the one where one click = one step.)
Find the device with `ls -l /dev/input/by-path/`, check with `evtest`, then enable the knob in
**Settings** (or the config file) and restart. "Reverse direction" and "steps per click" apply live.
Until it's wired, the **‹ ›** buttons under Effects do exactly the same thing.

The dial has 13 positions and wraps around. Turning it always switches to *One effect* at that position:

    1 None · 2 Black & white · 3 Sepia · 4 Vintage · 5 CRT scanlines · 6 Film grain · 7 Color shift
    8 Vivid · 9 Invert · 10 Posterize · 11 Pixelate · 12 Mirror · 13 Flip

Picking one of these in the panel moves the dial there, so the next click continues from it. The other
20 effects are available in the panel and the randomizer: Vignette, Bright, High contrast, Rotate 180°,
Kaleidoscope, Ripple, Fisheye, Swirl, Thermal camera, Night vision, Game Boy, Duotone, VHS tape, Glitch,
Chromatic aberration, Curved CRT, Trails, Neon edges, Halftone and Psychedelic.
If the screen is asleep, the first turn only wakes it.

## Behaviour notes

- **Clip playback** (Playback tab)
  - *Sequential* (default): list order, ticked clips only. Loops = 0 and no max time means each clip
    plays its full length once.
  - *Random*: a different ticked clip each time (never the same twice in a row). Needs both Loops and
    Max play time; they start at 20 and 1 minute.
  - *One*: the current clip loops forever.
  - **Loops** are extra repeats (0 = play once). Whichever of loops or max time is reached first moves on.
    Switching back to Sequential keeps the values you set. If no clips are ticked, the current clip just keeps looping.
- **Effects:** *One effect* or *Random* (default; a random 2–20 s, or a fixed time). "None" is an effect.
  Random picks uniformly from every effect including None, repeats allowed. The shown effect pulses.
- **Fit:** clips that aren't 4:3 are stretched to fill the screen (Settings → Conversion: stretch / fit with black
  bars / fill by cropping). Applies to clips converted from now on.
- **Storage:** new clips go to the first drive in the list with room, keeping its reserve free (2 GB on the SD).
  An upload is checked *before* it starts. A conversion needs the original plus the output, so very large
  files realistically need the USB drive.
- **YouTube:** the entry stays in the list; the video (≤480p, H.264 preferred) is fetched when it first plays,
  converted to 800×600 H.264 like an upload (so the first play waits for the conversion: roughly 3× the clip's
  length on a Zero), cached, then loops from disk. The cache (5 GB by default) lives on the first available drive, never eats
  into a drive's reserve, evicts oldest first, and never evicts what's playing. The Pi needs internet, and
  `yt-dlp` needs updating now and then.
- **Sleep:** stops playback and runs the display-off command; waking resumes. The Pi stays up so the panel
  stays reachable. By hand, from the schedule, or the knob wakes it.
- **Schedule (Settings tab):** each day has a wake time and a sleep time; tick *None* to skip either, per day,
  or set/clear every day at once. It uses the Pi's clock and time zone (shown on the tab) and waits until the
  clock is NTP-synced. If the Pi boots after a scheduled sleep, it comes up asleep. Manual sleep/wake sticks
  until the next scheduled time.
- **Settings tab:** every config value is editable, saved in `<data_dir>/settings.json` on top of your config
  file (the file itself is never rewritten; each changed value has "Reset to config file value").
  Most apply instantly; ones marked *needs restart* show a banner with a Restart button (systemd relaunches it).
  Only settings worth changing are listed. Ones that run commands on the Pi (the screen on/off commands, the
  mpv / ffmpeg / yt-dlp programs and their arguments) stay hidden, and the server refuses to change them, until you
  add `"allow_advanced_settings": true` to the config file and restart: that way the shared password alone can't run
  commands on the Pi. You'll need that for the display commands once the monitor arrives. Change the password from the
  same tab (it asks for the current one, then the new one twice).
- **Power cuts:** interrupted conversions are marked failed on boot and leftovers are swept.
- **Sign-in** lasts 30 days per device; changing the password signs every other device out. It's plain HTTP
  on your LAN: fine for a home network, but anyone sniffing it could read the password.
- **Pages vs tabs:** the panel is one page with tabs, so the Pi serves it once (cached with an ETag), the browser
  does the rendering, and it only polls for the tab you're looking at (and not at all when the browser tab is hidden).

## The video player (tube-render)

The screen is driven by **tube-render** (`render/`, Rust), not mpv: mpv can't run its effect shaders on the Zero's
GPU (OpenGL ES 2.0 only) and spent ~80% of the CPU just playing. tube-render decodes in hardware, hands frames to the
GPU without copying them, and draws each effect in one pass: 30 fps at ~12% CPU with any of the 33 effects
(measured on a Zero W at 800×600). The Python app talks to it over the same socket and commands it used for mpv.

- **Effects** are `render/shaders/<id>.frag` (GLSL ES 1.00; each defines `vec4 effect(vec2 uv)`). All are compiled
  and warmed up when it starts (~2.3 s), so switching is instant. Edit one, redeploy with `-NoBuild`, restart.
- **Build and deploy** from Windows: run `.\tools\deploy.ps1` (it cross-compiles for the Zero with Rust + zig, copies
  the binary, shaders and app to `/opt/tube`, keeps the previous version as `*.prev`, and restarts tube).
  One-time Pi setup: `tools/pi-dev-access.sh`.
- **Try it by hand** (stop tube first, it owns the screen):
  `tube-render --play clip.mp4 --effect vhs` or `--bench 3` to time every effect, `--list-modes` for screen modes.
- **Screen mode:** 800×600@60 when the screen offers it (clips are 800×600, so nothing is scaled); override with
  `player.render_mode`. **Fallback:** `"player": {"type": "mpv"}` brings back mpv (no effects).
- `python3 -m tube.diagnose /etc/tube/config.json` (as the tube user) still works and reports fps and drops.
- Its log goes to `journalctl -u tube`.

## Not verified on real hardware yet (check these first)

1. **Hardware H.264 encode:** `h264_v4l2m2m`. If conversion fails, fall back to
   `["-c:v","libx264","-preset","ultrafast","-crf","28"]` (slow on a Zero, but works).
2. **Screen off:** `vcgencmd display_power` only works on the legacy graphics stack. With KMS you may need
   another command, and your HDMI driver board may keep its backlight on with no signal. Set the display
   commands to whatever works (unlock the advanced settings first, see above).
3. **The browser UI** was checked by rendering every tab against a stand-in DOM and by testing the whole API,
   but not clicked through in a real browser.

## API (all JSON; send `X-Requested-With: tube` on non-GET)

    POST /api/login {password}            GET  /api/state | /api/status | /api/clips | /api/storage | /api/jobs
    POST /api/uploads/check {name,size}   PUT  /api/uploads/<id>   (raw body)   DELETE /api/uploads/<id>
    POST /api/clips/youtube {url}         PUT  /api/clips/order {ids}
    PATCH /api/clips/<id> {name?, selected?}   DELETE /api/clips/<id>   POST /api/clips/<id>/play
    PUT  /api/clips/selection {selected}  (select all / deselect all)
    GET/PUT /api/playback {mode, loops, max_seconds}   POST /api/playback/skip
    GET/PUT /api/effects {mode: fixed|random, effect_id, randomizer}   POST /api/knob/next|prev
    GET/PUT /api/schedule {all?, days?}   GET/PUT /api/settings {changes}   DELETE /api/settings/<key>
    POST /api/password {current,new}      POST /api/restart       POST /api/power {state: sleep|wake}
    DELETE /api/jobs                      (cancel every waiting/running conversion and upload)

Errors look like `{"error": {"code": "no_space", "message": "…"}}`.
