# tube-render

The video player: a single Rust binary for the Pi Zero W, with no runtime dependencies beyond the system's
graphics libraries (loaded at runtime).

```
MP4 ─► V4L2 hardware H.264 decoder ─► dma-buf ─► EGLImage texture ─► effect shader (GLES2) ─► KMS page flip
```

Decoded frames never touch the CPU. Every effect is compiled at start-up, so switching is instant. At 800×600,
30 fps it uses about 12% CPU; effects take 4–14 ms of GPU time per frame, out of a 33 ms budget.

**Why not mpv:** the Zero's GPU only offers OpenGL ES 2.0, which mpv's shader path doesn't support (it silently
drops effects), and copying every decoded frame through the CPU cost about 85% CPU before any effect.

## Modules

| File | Role |
|---|---|
| `main.rs` | Command line. |
| `daemon.rs` | The socket protocol tube uses (documented at the top of the file). |
| `playback.rs` | One clip: feeds the decoder, paces frames, loops. |
| `mp4.rs` | Minimal MP4 reader: sample table, Annex-B output. |
| `v4l2.rs` | The stateful hardware decoder, including its mid-stream buffer reconfiguration. |
| `video.rs` | Decoder buffers as GPU textures, without copies. |
| `effects.rs` | Compiles the shaders; feedback effects get their previous frame. |
| `screen.rs` | Picture fit, power animations, static, the green label and the VCR clock. |
| `kms.rs`, `egl.rs`, `gl.rs`, `dl.rs`, `sys.rs` | Display, GL context, GL calls, library loading, poll(2). |
| `player.rs` | `--play` and `--bench`, and the effect order. |

## Command line

Stop tube first (it owns the screen):

```sh
tube-render --play clip.mp4 --effect vhs    # one clip, one effect
tube-render --play clip.mp4 --bench 3       # time every effect, 3 s each
tube-render --list-modes                    # the screen's modes
```

`--mode WxH@HZ` picks a screen mode; `--format nv12|yu12|rgba` the decoder output (default rgba).

## Effects

| Group | Effects (default knob position) |
|---|---|
| Retro TV | Curved CRT (2), CRT scanlines (9), VHS tape (11), Security camera, Signal loss, Film grain, Vintage |
| Bad reception | Vertical roll, Antenna ghosting, RF interference, Weak signal, Composite bleed, Interlace, Phosphor afterglow, Picture breathing |
| Retro computer | Game Boy (6), CGA colours, Teletext, ASCII terminal (12), LED sign, Handheld LCD, Pixelate, Posterize (10) |
| Glitch & motion | Glitch (3), Datamosh (13), Trails (4), Motion heat, Chromatic aberration |
| Vision | Thermal camera (7), Night vision (8), Infrared film, Neon edges (5), Oscilloscope, Hologram |
| Colour & print | Halftone, Duotone, Black & white, Sepia, Color shift, Invert, High contrast, Vivid, Bright, Vignette |
| Warp | Kaleidoscope, Psychedelic, Swirl, Ripple, Fisheye |
| Flip | Mirror, Flip, Rotate 180° |

None is position 1. The knob's positions are a setting (`knob.effects`).

### Adding one

1. `shaders/<id>.frag`, GLSL ES 1.00, defining `vec4 effect(vec2 uv)`. Available: `src(uv)` (the video),
   `luma`, `hash`, and `u_time`, `u_frame`, `u_rand`, `u_size`. A file starting with `//! feedback` also gets
   `prev(uv)`, its own previous output.
2. Add it to `CATALOG` in `tube/effects.py` (name, group, cost) and to `ORDER` in `src/player.rs`, in the same
   place.
3. `--bench` it on the Pi: it must hold 30 fps.

## Building

Cross-compiled from Windows with [cargo-zigbuild](https://github.com/rust-cross/cargo-zigbuild):
`cargo zigbuild --release --target arm-unknown-linux-gnueabihf.2.36`. `tools/deploy.ps1` does this and installs it.
