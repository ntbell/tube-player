//! The last stage before the screen: where the picture sits on the tube's glass (zoom, stretch, shift,
//! rounded corners), plus the old-TV touches drawn over it: the power on/off animations, static
//! between channels and the on-screen channel label. Each costs nothing while it isn't showing; the
//! corner mask is four small squares.

use std::ffi::c_void;
use std::time::{Duration, Instant};

use crate::effects::Effects;
use crate::gl::{self, Gl};
use crate::video::{QUAD, VS};

/// Power-off: the picture collapses to a bright line, the line to a dot, and the dot fades.
const OFF_SQUEEZE: f32 = 0.18;
const OFF_LINE: f32 = 0.33;
pub const OFF_SECS: f32 = 0.6;
/// Power-on: a line grows across the middle, then opens up into the picture.
const ON_LINE: f32 = 0.1;
const ON_SECS: f32 = 0.45;

/// Where the picture goes, relative to the screen: `zoom` scales it (1 = fills the screen), `stretch`
/// widens or narrows it, `x`/`y` move it (fractions of the screen; +y is down), and `corner` rounds
/// its corners (radius as a fraction of the picture's height).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Fit {
    pub zoom: f32,
    pub stretch: f32,
    pub x: f32,
    pub y: f32,
    pub corner: f32,
}

impl Default for Fit {
    fn default() -> Fit {
        Fit { zoom: 1.0, stretch: 1.0, x: 0.0, y: 0.0, corner: 0.0 }
    }
}

enum Power {
    On,
    TurningOff(Instant),
    /// Starts with the first video frame after the screen comes back.
    TurningOn(Option<Instant>),
}

const SOLID_FS: &str = "
precision mediump float;
uniform vec4 u_color;
void main() { gl_FragColor = u_color; }";

const NOISE_FS: &str = "
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform float u_seed;
varying vec2 v_uv;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
    vec2 cell = floor(gl_FragCoord.xy / 2.0);
    float n = hash(cell + vec2(u_seed * 137.0, u_seed * 71.0));
    float band = 0.8 + 0.2 * sin(v_uv.y * 9.0 + u_seed * 60.0);
    float line = hash(vec2(floor(gl_FragCoord.y / 2.0), u_seed * 13.0));
    gl_FragColor = vec4(vec3(n * band * (0.85 + 0.3 * line)), 1.0);
}";

/// Drawn into one corner square: black outside the quarter circle centred at `u_center`.
const MASK_FS: &str = "
precision mediump float;
uniform vec2 u_center;
uniform float u_px;
varying vec2 v_uv;
void main() {
    float d = length(v_uv - u_center);
    gl_FragColor = vec4(0.0, 0.0, 0.0, smoothstep(1.0 - u_px, 1.0 + u_px, d));
}";

const TEXT_FS: &str = "
precision mediump float;
uniform sampler2D u_img;
uniform vec4 u_color;
varying vec2 v_uv;
void main() { gl_FragColor = vec4(u_color.rgb, u_color.a * texture2D(u_img, v_uv).a); }";

/// One line of on-screen text: a tiny 5x7-font texture shown until `until`.
struct Text {
    tex: u32,
    cols: i32,
    until: Option<Instant>,
}

impl Text {
    fn showing(&self, now: Instant) -> bool {
        self.until.is_some_and(|t| now < t)
    }
}

pub struct Screen {
    gl: Gl,
    w: i32,
    h: i32,
    pub fit: Fit,
    pub animate_power: bool,
    power: Power,
    static_until: Option<Instant>,
    static_hold: bool,
    label: Text, // channel number, top right
    clock: Text, // VCR clock, bottom left
    solid: u32,
    u_color: i32,
    noise: u32,
    u_seed: i32,
    mask: u32,
    u_center: i32,
    u_px: i32,
    text: u32,
    u_tcolor: i32,
    rng: u32,
}

fn text_texture(gl: &Gl) -> u32 {
    let mut tex = 0;
    unsafe {
        (gl.glGenTextures)(1, &mut tex);
        (gl.glBindTexture)(gl::TEXTURE_2D, tex);
        (gl.glTexParameteri)(gl::TEXTURE_2D, gl::TEXTURE_MIN_FILTER, gl::NEAREST);
        (gl.glTexParameteri)(gl::TEXTURE_2D, gl::TEXTURE_MAG_FILTER, gl::NEAREST);
        (gl.glTexParameteri)(gl::TEXTURE_2D, gl::TEXTURE_WRAP_S, gl::CLAMP_TO_EDGE);
        (gl.glTexParameteri)(gl::TEXTURE_2D, gl::TEXTURE_WRAP_T, gl::CLAMP_TO_EDGE);
    }
    tex
}

/// Rasterises `text` into `t`'s texture and shows it for `secs`.
fn set_text(gl: &Gl, t: &mut Text, text: &str, secs: f32) {
    let chars: Vec<char> = text.to_uppercase().chars().take(24).collect();
    if chars.is_empty() || secs <= 0.0 {
        t.until = None;
        return;
    }
    let cols = chars.len() * 6 - 1;
    let mut px = vec![0u8; cols * 7 * 4];
    for (i, &c) in chars.iter().enumerate() {
        for (row, bits) in glyph(c).iter().enumerate() {
            for col in 0..5 {
                if bits & (0x10 >> col) != 0 {
                    let o = (row * cols + i * 6 + col) * 4;
                    px[o..o + 4].copy_from_slice(&[255, 255, 255, 255]);
                }
            }
        }
    }
    unsafe {
        (gl.glBindTexture)(gl::TEXTURE_2D, t.tex);
        (gl.glTexImage2D)(gl::TEXTURE_2D, 0, gl::RGBA as i32, cols as i32, 7, 0, gl::RGBA, gl::UNSIGNED_BYTE,
            px.as_ptr() as *const c_void);
    }
    t.cols = cols as i32;
    t.until = Some(Instant::now() + Duration::from_secs_f32(secs));
}

impl Screen {
    pub fn new(w: u32, h: u32) -> Result<Screen, String> {
        let gl = Gl::load()?;
        let solid = gl.program(VS, SOLID_FS)?;
        let noise = gl.program(VS, NOISE_FS)?;
        let mask = gl.program(VS, MASK_FS)?;
        let text = gl.program(VS, TEXT_FS)?;
        let label = Text { tex: text_texture(&gl), cols: 0, until: None };
        let clock = Text { tex: text_texture(&gl), cols: 0, until: None };
        unsafe {
            (gl.glUseProgram)(text);
            (gl.glUniform1i)(gl.uniform(text, "u_img"), 0);
            (gl.glBlendFunc)(gl::SRC_ALPHA, gl::ONE_MINUS_SRC_ALPHA);
            (gl.glVertexAttribPointer)(0, 2, gl::FLOAT, 0, 0, QUAD.as_ptr() as *const c_void);
            (gl.glEnableVertexAttribArray)(0);
        }
        Ok(Screen {
            u_color: gl.uniform(solid, "u_color"),
            u_seed: gl.uniform(noise, "u_seed"),
            u_center: gl.uniform(mask, "u_center"),
            u_px: gl.uniform(mask, "u_px"),
            u_tcolor: gl.uniform(text, "u_color"),
            gl,
            w: w as i32,
            h: h as i32,
            fit: Fit::default(),
            animate_power: true,
            power: Power::On,
            static_until: None,
            static_hold: false,
            label,
            clock,
            solid,
            noise,
            mask,
            text,
            rng: 0x2545_F491,
        })
    }

    /// Starts the power-off animation; false if it's off or there's no picture to animate.
    pub fn start_off(&mut self, picture: bool) -> bool {
        self.static_until = None;
        self.static_hold = false;
        self.label.until = None;
        self.clock.until = None;
        if self.animate_power && picture {
            self.power = Power::TurningOff(Instant::now());
            true
        } else {
            self.power = Power::On;
            false
        }
    }

    pub fn off_done(&self) -> bool {
        matches!(self.power, Power::TurningOff(t) if t.elapsed().as_secs_f32() >= OFF_SECS)
    }

    pub fn turning_off(&self) -> bool {
        matches!(self.power, Power::TurningOff(_))
    }

    /// The screen came back on: the next video frame opens up from a line.
    pub fn start_on(&mut self) {
        self.power = if self.animate_power { Power::TurningOn(None) } else { Power::On };
    }

    pub fn finish_off(&mut self) {
        self.power = Power::On;
    }

    pub fn show_static(&mut self, ms: u64) {
        self.static_until = (ms > 0).then(|| Instant::now() + Duration::from_millis(ms));
    }

    /// Shows `text` (letters, digits, space, - : .) at the top right for `secs`, in channel green.
    pub fn show_label(&mut self, text: &str, secs: f32) {
        set_text(&self.gl, &mut self.label, text, secs);
    }

    /// Shows the VCR clock text at the bottom left for `secs`.
    pub fn show_clock(&mut self, text: &str, secs: f32) {
        set_text(&self.gl, &mut self.clock, text, secs);
    }

    fn static_on(&self, now: Instant) -> bool {
        self.static_hold || self.static_until.is_some_and(|t| now < t)
    }

    /// Static is covering the picture right now.
    pub fn static_showing(&self) -> bool {
        self.static_on(Instant::now())
    }

    /// Keeps the static up (past its time if need be) while the next clip loads, so the old
    /// picture never freezes on screen; released once the new clip's first frame is up.
    pub fn hold_static(&mut self, on: bool) {
        self.static_hold = on;
    }

    /// Something is moving on screen even without video (the daemon then redraws on its own).
    pub fn busy(&self) -> bool {
        let now = Instant::now();
        matches!(self.power, Power::TurningOff(_))
            || self.static_on(now)
            || [&self.label, &self.clock].iter().any(|t| t.until.is_some_and(|u| now < u + Duration::from_millis(50)))
    }

    /// The picture's rectangle on the glass: [x, y, w, h], y counting up from the bottom (GL).
    fn rect(&self) -> [f32; 4] {
        let f = self.fit;
        let (sw, sh) = (self.w as f32, self.h as f32);
        let (w, h) = (sw * f.zoom * f.stretch, sh * f.zoom);
        let (cx, cy) = (sw / 2.0 + f.x * sw, sh / 2.0 - f.y * sh);
        [cx - w / 2.0, cy - h / 2.0, w, h]
    }

    /// Composes one screen image (not yet shown): video `tex` through `effect`, or black if None.
    pub fn frame(&mut self, fx: &mut Effects, effect: usize, tex: Option<u32>) {
        let now = Instant::now();
        let r = self.rect();
        let (cx, cy) = (r[0] + r[2] / 2.0, r[1] + r[3] / 2.0);
        let mut pic = Some(r); // where the picture is drawn (squeezed during the animations)
        let mut flash = 0.0; // white over the picture
        let mut glow: Option<([f32; 4], f32)> = None; // a bright line or dot instead of the picture
        if let Power::TurningOn(None) = self.power {
            if tex.is_some() {
                self.power = Power::TurningOn(Some(now));
            } else {
                pic = None;
            }
        }
        match self.power {
            Power::On | Power::TurningOn(None) => {}
            Power::TurningOff(t0) => {
                let t = (now - t0).as_secs_f32();
                pic = None;
                if t < OFF_SQUEEZE {
                    let k = t / OFF_SQUEEZE;
                    let h = (r[3] * (1.0 - k) * (1.0 - k)).max(3.0);
                    pic = Some([r[0], cy - h / 2.0, r[2], h]);
                    flash = 0.85 * k;
                } else if t < OFF_LINE {
                    let k = (t - OFF_SQUEEZE) / (OFF_LINE - OFF_SQUEEZE);
                    let w = (r[2] * (1.0 - k)).max(6.0);
                    glow = Some(([cx - w / 2.0, cy - 1.5, w, 3.0], 1.0));
                } else {
                    let k = ((t - OFF_LINE) / (OFF_SECS - OFF_LINE)).min(1.0);
                    glow = Some(([cx - 3.0, cy - 3.0, 6.0, 6.0], 1.0 - k));
                }
            }
            Power::TurningOn(Some(t0)) => {
                let t = (now - t0).as_secs_f32();
                if t < ON_LINE {
                    let w = (r[2] * t / ON_LINE).max(6.0);
                    pic = None;
                    glow = Some(([cx - w / 2.0, cy - 1.5, w, 3.0], 1.0));
                } else if t < ON_SECS {
                    let k = (t - ON_LINE) / (ON_SECS - ON_LINE);
                    let e = 1.0 - (1.0 - k).powi(3);
                    let h = (r[3] * e).max(3.0);
                    pic = Some([r[0], cy - h / 2.0, r[2], h]);
                    flash = 0.85 * (1.0 - k);
                } else {
                    self.power = Power::On;
                }
            }
        }

        let gl = &self.gl;
        unsafe {
            (gl.glBindFramebuffer)(gl::FRAMEBUFFER, 0);
            (gl.glClearColor)(0.0, 0.0, 0.0, 1.0);
            (gl.glClear)(gl::COLOR_BUFFER_BIT);
        }
        if let Some(p) = pic {
            let vp = ivp(p);
            if self.static_on(now) {
                self.rng ^= self.rng << 13;
                self.rng ^= self.rng >> 17;
                self.rng ^= self.rng << 5;
                unsafe {
                    (gl.glViewport)(vp[0], vp[1], vp[2], vp[3]);
                    (gl.glUseProgram)(self.noise);
                    (gl.glUniform1f)(self.u_seed, (self.rng >> 8) as f32 / (1u32 << 24) as f32);
                    (gl.glDrawArrays)(gl::TRIANGLE_STRIP, 0, 4);
                }
            } else if let Some(t) = tex {
                fx.draw(effect, t, vp);
            }
            if flash > 0.0 {
                self.solid(vp, [1.0, 1.0, 1.0, flash]);
            }
        }
        if let Some((g, a)) = glow {
            self.solid(ivp(g), [1.0, 1.0, 1.0, a]);
        }
        if matches!(self.power, Power::On) {
            let s = (r[3] / 600.0 * 5.0).round().max(2.0); // one font pixel: 5 px at 600 lines
            if self.label.showing(now) {
                let tw = self.label.cols as f32 * s;
                self.text_at(&self.label, r[0] + r[2] * 0.93 - tw, r[1] + r[3] * 0.92 - 7.0 * s, s, [0.35, 1.0, 0.35]);
            }
            if self.clock.showing(now) {
                self.text_at(&self.clock, r[0] + r[2] * 0.07, r[1] + r[3] * 0.08, s, [0.95, 0.95, 0.95]);
            }
        }
        if self.fit.corner > 0.0 {
            self.corners(r);
        }
    }

    fn solid(&self, vp: [i32; 4], c: [f32; 4]) {
        let gl = &self.gl;
        unsafe {
            (gl.glEnable)(gl::BLEND);
            (gl.glViewport)(vp[0], vp[1], vp[2], vp[3]);
            (gl.glUseProgram)(self.solid);
            (gl.glUniform4f)(self.u_color, c[0], c[1], c[2], c[3]);
            (gl.glDrawArrays)(gl::TRIANGLE_STRIP, 0, 4);
            (gl.glDisable)(gl::BLEND);
        }
    }

    /// On-screen text with a dark shadow, like an old TV's or VCR's: bottom-left corner at (x, y),
    /// `s` screen pixels per font pixel.
    fn text_at(&self, t: &Text, x: f32, y: f32, s: f32, rgb: [f32; 3]) {
        let (tw, th) = (t.cols as f32 * s, 7.0 * s);
        let gl = &self.gl;
        unsafe {
            (gl.glEnable)(gl::BLEND);
            (gl.glUseProgram)(self.text);
            (gl.glActiveTexture)(gl::TEXTURE0);
            (gl.glBindTexture)(gl::TEXTURE_2D, t.tex);
            let shadow = (s * 0.6).round().max(1.0);
            for (dx, dy, c) in [(shadow, -shadow, [0.0, 0.0, 0.0, 0.75]), (0.0, 0.0, [rgb[0], rgb[1], rgb[2], 1.0])] {
                let vp = ivp([x + dx, y + dy, tw, th]);
                (gl.glViewport)(vp[0], vp[1], vp[2], vp[3]);
                (gl.glUniform4f)(self.u_tcolor, c[0], c[1], c[2], c[3]);
                (gl.glDrawArrays)(gl::TRIANGLE_STRIP, 0, 4);
            }
            (gl.glDisable)(gl::BLEND);
        }
    }

    /// Rounds the picture's corners with a black quarter-circle mask in each corner.
    fn corners(&self, r: [f32; 4]) {
        let rad = (self.fit.corner * r[3]).min(r[2] / 2.0).min(r[3] / 2.0);
        if rad < 1.0 {
            return;
        }
        let gl = &self.gl;
        unsafe {
            (gl.glEnable)(gl::BLEND);
            (gl.glUseProgram)(self.mask);
            (gl.glUniform1f)(self.u_px, 1.0 / rad);
            // (square's x, y in GL coordinates, circle centre in the square's uv with y down)
            let squares = [
                (r[0], r[1] + r[3] - rad, [1.0, 1.0]),               // top left
                (r[0] + r[2] - rad, r[1] + r[3] - rad, [0.0, 1.0]),  // top right
                (r[0], r[1], [1.0, 0.0]),                            // bottom left
                (r[0] + r[2] - rad, r[1], [0.0, 0.0]),               // bottom right
            ];
            for (x, y, c) in squares {
                let vp = ivp([x, y, rad, rad]);
                (gl.glViewport)(vp[0], vp[1], vp[2], vp[3]);
                (gl.glUniform2f)(self.u_center, c[0], c[1]);
                (gl.glDrawArrays)(gl::TRIANGLE_STRIP, 0, 4);
            }
            (gl.glDisable)(gl::BLEND);
        }
    }
}

fn ivp(r: [f32; 4]) -> [i32; 4] {
    let (x0, y0) = (r[0].round() as i32, r[1].round() as i32);
    let (x1, y1) = ((r[0] + r[2]).round() as i32, (r[1] + r[3]).round() as i32);
    [x0, y0, (x1 - x0).max(1), (y1 - y0).max(1)]
}

/// 5x7 glyphs, one byte per row (bit 4 = leftmost column).
fn glyph(c: char) -> [u8; 7] {
    match c {
        '0' => [0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E],
        '1' => [0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E],
        '2' => [0x0E, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1F],
        '3' => [0x1F, 0x02, 0x04, 0x02, 0x01, 0x11, 0x0E],
        '4' => [0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02],
        '5' => [0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E],
        '6' => [0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E],
        '7' => [0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08],
        '8' => [0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E],
        '9' => [0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C],
        'A' => [0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11],
        'B' => [0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E],
        'C' => [0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E],
        'D' => [0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C],
        'E' => [0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F],
        'F' => [0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10],
        'G' => [0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F],
        'H' => [0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11],
        'I' => [0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E],
        'J' => [0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C],
        'K' => [0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11],
        'L' => [0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F],
        'M' => [0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11],
        'N' => [0x11, 0x11, 0x19, 0x15, 0x13, 0x11, 0x11],
        'O' => [0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E],
        'P' => [0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10],
        'Q' => [0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D],
        'R' => [0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11],
        'S' => [0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E],
        'T' => [0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04],
        'U' => [0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E],
        'V' => [0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04],
        'W' => [0x11, 0x11, 0x11, 0x15, 0x15, 0x15, 0x0A],
        'X' => [0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11],
        'Y' => [0x11, 0x11, 0x11, 0x0A, 0x04, 0x04, 0x04],
        'Z' => [0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F],
        '-' => [0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00],
        ':' => [0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x0C, 0x00],
        '.' => [0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C],
        _ => [0; 7],
    }
}
