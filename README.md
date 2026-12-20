# tube

A display piece: an LCD inside an old CRT TV cabinet, driven by a Raspberry Pi Zero W. It loops video clips
through 53 live GPU effects at 30 fps (about 12% CPU), with an old-TV feel (static between clips, a
switch-off dot, a VCR clock), a channel knob, and a web panel at **http://tube.local**.

| The TV | Playing | Inside |
|---|---|---|
| [![The TV on a shelf](docs/photos/cabinet.jpg)](docs/photos/cabinet.jpg) | [![A clip playing with an effect](docs/photos/playing.jpg)](docs/photos/playing.jpg) | [![Pi Zero, LCD driver board and knob encoder inside the cabinet](docs/photos/internals.jpg)](docs/photos/internals.jpg) |

| Clips | Playback |
|---|---|
| [![Clips tab](docs/screenshots/clips.png)](docs/screenshots/clips.png) | [![Playback tab](docs/screenshots/playback.png)](docs/screenshots/playback.png) |

| Settings | On a phone |
|---|---|
| [![Settings tab](docs/screenshots/settings.png)](docs/screenshots/settings.png) | [![Playback on a phone](docs/screenshots/phone-playback.png)](docs/screenshots/phone-playback.png) |

*The panel screenshots use generated test-pattern clips.*

## Features

- **Clips:** upload videos or GIFs, or paste YouTube links; everything is converted to 800×600 H.264 on the Pi
  (files already in that format are just copied). Play them in order, at random, or one on repeat.
- **Effects:** 53 GPU shaders (CRT, VHS, bad reception, Game Boy, thermal camera…), one at a time, in order or
  at random from the ones you tick. A rotary knob steps through your favourites, showing each name briefly.
- **Like a real TV:** static between clips, switch-off/switch-on animations, a VCR clock every five minutes, and
  sliders to fit the picture to the tube's glass.
- **Runs itself:** a weekly on/off schedule; a read-only SD card, so pulling the plug is safe.
- **Panel:** works on phones and desktops; LAN only, one password.

## Repository

| Folder | What |
|---|---|
| [`tube/`](tube/README.md) | The app (Python, standard library only): web panel, clips, conversions, YouTube, schedule, knob. |
| [`render/`](render/README.md) | `tube-render` (Rust): hardware decode, zero-copy frames, one GPU pass per effect. |
| [`tools/`](tools/README.md) | Deploy from Windows, and one-time Pi setup scripts. |
| [`docs/setup.md`](docs/setup.md) | Setting up the Pi, the screen and the knob. |
| `tests/smoke.py` | End-to-end tests (Linux; a real server, ffmpeg, and a mock player). |

## Quick start

1. Set up the Pi: [docs/setup.md](docs/setup.md).
2. From Windows: `. .\tools\env.ps1; .\tools\deploy.ps1` builds the renderer, installs everything and restarts.
3. Open http://tube.local.

To try the panel on a computer: `TUBE_CONFIG=config.dev.json python3 -m tube` serves http://localhost:8080
(password `dev`) with a mock player. Tests: `python3 tests/smoke.py`.

## Security

LAN only, one shared password, plain HTTP: keep it on a home network you trust, never on the internet. The Pi's
firewall and the service's sandbox back that up; see [SECURITY.md](SECURITY.md).
