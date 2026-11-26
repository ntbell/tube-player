//! Live effects: every `<id>.frag` in the shader folder is compiled at start-up, so switching
//! effects is just a different program on the next frame. Effects whose file starts with
//! `//! feedback` also get their own previous output (`prev(uv)`) through two ping-pong textures.

use std::path::Path;
use std::ptr;
use std::time::Instant;

use crate::gl::{self, Gl};
use crate::video::VS;

/// Prepended to every effect. An effect file defines `vec4 effect(vec2 uv)`.
const PRELUDE: &str = "
#extension GL_OES_EGL_image_external : require
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform samplerExternalOES u_tex;
uniform sampler2D u_prev;
uniform vec2 u_size;    // picture size in pixels
uniform float u_time;   // seconds, wraps every hour
uniform float u_frame;  // frames shown, wraps
uniform float u_rand;   // new random number in [0,1) every frame
varying vec2 v_uv;      // (0,0) = top-left of the picture
vec4 src(vec2 uv) { return texture2D(u_tex, uv); }
vec4 prev(vec2 uv) { return texture2D(u_prev, vec2(uv.x, 1.0 - uv.y)); }
float luma(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
#line 1
";

const SUFFIX: &str = "\nvoid main() { gl_FragColor = effect(v_uv); }\n";

const COPY_FS: &str = "
precision mediump float;
uniform sampler2D u_img;
varying vec2 v_uv;
void main() { gl_FragColor = texture2D(u_img, vec2(v_uv.x, 1.0 - v_uv.y)); }";

pub struct Effect {
    pub id: String,
    prog: u32,
    feedback: bool,
    u_size: i32,
    u_time: i32,
    u_frame: i32,
    u_rand: i32,
}

pub struct Effects {
    gl: Gl,
    pub list: Vec<Effect>,
    copy: u32,
    fbo: [u32; 2],
    fbtex: [u32; 2],
    cur: usize,
    last_feedback: Option<usize>,
    w: i32,
    h: i32,
    frame: u32,
    rng: u32,
    t0: Instant,
}

impl Effects {
    /// Compiles every effect in `dir`. `order` puts those ids first (the rest follow by name).
    pub fn load(dir: &Path, w: u32, h: u32, order: &[&str]) -> Result<Effects, String> {
        let gl = Gl::load()?;
        let mut files: Vec<_> = std::fs::read_dir(dir)
            .map_err(|e| format!("can't read shader folder {}: {e}", dir.display()))?
            .filter_map(|e| e.ok().map(|e| e.path()))
            .filter(|p| p.extension().is_some_and(|x| x == "frag"))
            .collect();
        let rank = |p: &Path| {
            let id = p.file_stem().unwrap().to_string_lossy().into_owned();
            (order.iter().position(|o| *o == id).unwrap_or(usize::MAX), id)
        };
        files.sort_by_key(|p| rank(p));
        let mut list = Vec::new();
        for path in files {
            let id = path.file_stem().unwrap().to_string_lossy().into_owned();
            let body = std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
            let feedback = body.starts_with("//! feedback");
            let src = format!("{PRELUDE}{body}{SUFFIX}");
            let prog = gl.program(VS, &src).map_err(|e| format!("effect {id}: {e}"))?;
            unsafe {
                (gl.glUseProgram)(prog);
                (gl.glUniform1i)(gl.uniform(prog, "u_tex"), 0);
                (gl.glUniform1i)(gl.uniform(prog, "u_prev"), 1);
            }
            list.push(Effect {
                u_size: gl.uniform(prog, "u_size"),
                u_time: gl.uniform(prog, "u_time"),
                u_frame: gl.uniform(prog, "u_frame"),
                u_rand: gl.uniform(prog, "u_rand"),
                id,
                prog,
                feedback,
            });
        }
        if list.is_empty() {
            return Err(format!("no .frag effects in {}", dir.display()));
        }
        let copy = gl.program(VS, COPY_FS)?;
        unsafe {
            (gl.glUseProgram)(copy);
            (gl.glUniform1i)(gl.uniform(copy, "u_img"), 0);
        }
        let mut fx = Effects {
            gl,
            list,
            copy,
            fbo: [0; 2],
            fbtex: [0; 2],
            cur: 0,
            last_feedback: None,
            w: w as i32,
            h: h as i32,
            frame: 0,
            rng: 0x9E37_79B9,
            t0: Instant::now(),
        };
        if fx.list.iter().any(|e| e.feedback) {
            fx.make_feedback_targets()?;
        }
        Ok(fx)
    }

    fn make_feedback_targets(&mut self) -> Result<(), String> {
        let gl = &self.gl;
        unsafe {
            for i in 0..2 {
                (gl.glGenTextures)(1, &mut self.fbtex[i]);
                (gl.glBindTexture)(gl::TEXTURE_2D, self.fbtex[i]);
                (gl.glTexImage2D)(gl::TEXTURE_2D, 0, gl::RGBA as i32, self.w, self.h, 0, gl::RGBA, gl::UNSIGNED_BYTE, ptr::null());
                (gl.glTexParameteri)(gl::TEXTURE_2D, gl::TEXTURE_MIN_FILTER, gl::LINEAR);
                (gl.glTexParameteri)(gl::TEXTURE_2D, gl::TEXTURE_MAG_FILTER, gl::LINEAR);
                (gl.glTexParameteri)(gl::TEXTURE_2D, gl::TEXTURE_WRAP_S, gl::CLAMP_TO_EDGE);
                (gl.glTexParameteri)(gl::TEXTURE_2D, gl::TEXTURE_WRAP_T, gl::CLAMP_TO_EDGE);
                (gl.glGenFramebuffers)(1, &mut self.fbo[i]);
                (gl.glBindFramebuffer)(gl::FRAMEBUFFER, self.fbo[i]);
                (gl.glFramebufferTexture2D)(gl::FRAMEBUFFER, gl::COLOR_ATTACHMENT0, gl::TEXTURE_2D, self.fbtex[i], 0);
                if (gl.glCheckFramebufferStatus)(gl::FRAMEBUFFER) != gl::FRAMEBUFFER_COMPLETE {
                    return Err("the GPU can't render into an RGBA texture (needed for trails)".into());
                }
            }
            (gl.glBindFramebuffer)(gl::FRAMEBUFFER, 0);
        }
        Ok(())
    }

    pub fn index(&self, id: &str) -> Option<usize> {
        self.list.iter().position(|e| e.id == id)
    }

    /// Draws video texture `tex` through effect `e` onto the screen, into the rectangle
    /// `vp` = [x, y, w, h] (GL window coordinates: y counts up from the bottom).
    pub fn draw(&mut self, e: usize, tex: u32, vp: [i32; 4]) {
        self.frame = self.frame.wrapping_add(1);
        self.rng ^= self.rng << 13;
        self.rng ^= self.rng >> 17;
        self.rng ^= self.rng << 5;
        let t = self.t0.elapsed().as_secs_f32() % 3600.0;
        let rand = (self.rng >> 8) as f32 / (1u32 << 24) as f32;
        let gl = &self.gl;
        let ef = &self.list[e];
        unsafe {
            (gl.glUseProgram)(ef.prog);
            (gl.glUniform2f)(ef.u_size, self.w as f32, self.h as f32);
            (gl.glUniform1f)(ef.u_time, t);
            (gl.glUniform1f)(ef.u_frame, (self.frame % 1_000_000) as f32);
            (gl.glUniform1f)(ef.u_rand, rand);
            (gl.glActiveTexture)(gl::TEXTURE0);
            (gl.glBindTexture)(gl::TEXTURE_EXTERNAL_OES, tex);
            if !ef.feedback {
                (gl.glViewport)(vp[0], vp[1], vp[2], vp[3]);
                (gl.glDrawArrays)(gl::TRIANGLE_STRIP, 0, 4);
                self.last_feedback = None;
                return;
            }
            let (cur, prev) = (self.cur, 1 - self.cur);
            if self.last_feedback != Some(e) {
                // Entering a feedback effect: start from black instead of an old trail.
                for i in 0..2 {
                    (gl.glBindFramebuffer)(gl::FRAMEBUFFER, self.fbo[i]);
                    (gl.glClearColor)(0.0, 0.0, 0.0, 1.0);
                    (gl.glClear)(gl::COLOR_BUFFER_BIT);
                }
            }
            (gl.glBindFramebuffer)(gl::FRAMEBUFFER, self.fbo[cur]);
            (gl.glViewport)(0, 0, self.w, self.h);
            (gl.glActiveTexture)(gl::TEXTURE1);
            (gl.glBindTexture)(gl::TEXTURE_2D, self.fbtex[prev]);
            (gl.glActiveTexture)(gl::TEXTURE0);
            (gl.glDrawArrays)(gl::TRIANGLE_STRIP, 0, 4);
            (gl.glBindFramebuffer)(gl::FRAMEBUFFER, 0);
            (gl.glViewport)(vp[0], vp[1], vp[2], vp[3]);
            (gl.glUseProgram)(self.copy);
            (gl.glBindTexture)(gl::TEXTURE_2D, self.fbtex[cur]);
            (gl.glDrawArrays)(gl::TRIANGLE_STRIP, 0, 4);
            self.cur = prev;
        }
        self.last_feedback = Some(e);
    }

    /// Draws every effect once (never shown) so the driver finishes preparing each shader now,
    /// not on the first visible frame after a switch (that cost up to ~90 ms and dropped frames).
    pub fn warm_up(&mut self, tex: u32) {
        let full = [0, 0, self.w, self.h];
        for e in 0..self.list.len() {
            self.draw(e, tex, full);
        }
        unsafe {
            (self.gl.glClearColor)(0.0, 0.0, 0.0, 1.0);
            (self.gl.glClear)(gl::COLOR_BUFFER_BIT);
        }
        self.finish();
        self.last_feedback = None;
    }

    pub fn clear_black(&mut self) {
        unsafe {
            (self.gl.glBindFramebuffer)(gl::FRAMEBUFFER, 0);
            (self.gl.glClearColor)(0.0, 0.0, 0.0, 1.0);
            (self.gl.glClear)(gl::COLOR_BUFFER_BIT);
        }
        self.last_feedback = None;
    }

    /// Waits for the GPU to finish (benchmarking only).
    pub fn finish(&self) {
        unsafe { (self.gl.glFinish)() }
    }
}
