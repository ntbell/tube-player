//! Draws decoded frames: each decoder buffer is imported once as an EGLImage (zero copy) and
//! sampled through an external texture by a single fullscreen quad.

use std::ffi::c_void;
use std::ptr;

use crate::egl::Display;
use crate::gl::{self, Gl};
use crate::v4l2::{CaptureLayout, FMT_NV12, FMT_RGBA, FMT_YU12};

const EGL_LINUX_DMA_BUF_EXT: u32 = 0x3270;
const EGL_WIDTH: i32 = 0x3057;
const EGL_HEIGHT: i32 = 0x3056;
const EGL_LINUX_DRM_FOURCC_EXT: i32 = 0x3271;
const EGL_DMA_BUF_PLANE0_FD_EXT: i32 = 0x3272;
const EGL_DMA_BUF_PLANE0_OFFSET_EXT: i32 = 0x3273;
const EGL_DMA_BUF_PLANE0_PITCH_EXT: i32 = 0x3274;
const EGL_DMA_BUF_PLANE1_FD_EXT: i32 = 0x3275;
const EGL_DMA_BUF_PLANE1_OFFSET_EXT: i32 = 0x3276;
const EGL_DMA_BUF_PLANE1_PITCH_EXT: i32 = 0x3277;
const EGL_DMA_BUF_PLANE2_FD_EXT: i32 = 0x3278;
const EGL_DMA_BUF_PLANE2_OFFSET_EXT: i32 = 0x3279;
const EGL_DMA_BUF_PLANE2_PITCH_EXT: i32 = 0x327A;
const EGL_YUV_COLOR_SPACE_HINT_EXT: i32 = 0x327B;
const EGL_SAMPLE_RANGE_HINT_EXT: i32 = 0x327C;
const EGL_ITU_REC709_EXT: i32 = 0x327F;
const EGL_YUV_NARROW_RANGE_EXT: i32 = 0x3283;
const EGL_NONE: i32 = 0x3038;

// DRM fourccs match V4L2's for these formats (NV12, YU12 = DRM YUV420, AB24 = DRM ABGR8888).

type CreateImage = unsafe extern "C" fn(*mut c_void, *mut c_void, u32, *mut c_void, *const i32) -> *mut c_void;
type TargetTexture = unsafe extern "C" fn(u32, *mut c_void);

const VS: &str = "
attribute vec2 a_pos;
varying vec2 v_uv;
void main() {
    v_uv = vec2(a_pos.x * 0.5 + 0.5, 0.5 - a_pos.y * 0.5);
    gl_Position = vec4(a_pos, 0.0, 1.0);
}";

const FS_PLAIN: &str = "
#extension GL_OES_EGL_image_external : require
precision mediump float;
uniform samplerExternalOES u_tex;
varying vec2 v_uv;
void main() { gl_FragColor = texture2D(u_tex, v_uv); }";

static QUAD: [f32; 8] = [-1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0];

pub struct VideoRenderer {
    gl: Gl,
    target_texture: TargetTexture,
    images: Vec<*mut c_void>,
    textures: Vec<u32>,
    program: u32,
    /// Re-attach the image to its texture before every draw (needed if the driver caches a converted copy).
    pub retarget_each_frame: bool,
}

impl VideoRenderer {
    pub fn new(d: &Display, layout: &CaptureLayout, width: u32, height: u32) -> Result<VideoRenderer, String> {
        let gl = Gl::load()?;
        let create: CreateImage = unsafe { std::mem::transmute(d.proc_address("eglCreateImageKHR")?) };
        let target_texture: TargetTexture =
            unsafe { std::mem::transmute(d.proc_address("glEGLImageTargetTexture2DOES")?) };
        let mut images = Vec::new();
        let mut textures = Vec::new();
        for &fd in &layout.dmabufs {
            let attrs = image_attrs(layout, fd, width, height);
            let img = unsafe { create(d.dpy, ptr::null_mut(), EGL_LINUX_DMA_BUF_EXT, ptr::null_mut(), attrs.as_ptr()) };
            if img.is_null() {
                return Err(format!(
                    "the GPU refused to import a decoded frame as {} (EGL error 0x{:x})",
                    String::from_utf8_lossy(&layout.fourcc.to_le_bytes()),
                    unsafe { (d.egl.eglGetError)() }
                ));
            }
            let mut tex = 0;
            unsafe {
                (gl.glGenTextures)(1, &mut tex);
                (gl.glBindTexture)(gl::TEXTURE_EXTERNAL_OES, tex);
                (gl.glTexParameteri)(gl::TEXTURE_EXTERNAL_OES, gl::TEXTURE_MIN_FILTER, gl::LINEAR);
                (gl.glTexParameteri)(gl::TEXTURE_EXTERNAL_OES, gl::TEXTURE_MAG_FILTER, gl::LINEAR);
                (gl.glTexParameteri)(gl::TEXTURE_EXTERNAL_OES, gl::TEXTURE_WRAP_S, gl::CLAMP_TO_EDGE);
                (gl.glTexParameteri)(gl::TEXTURE_EXTERNAL_OES, gl::TEXTURE_WRAP_T, gl::CLAMP_TO_EDGE);
                target_texture(gl::TEXTURE_EXTERNAL_OES, img);
            }
            images.push(img);
            textures.push(tex);
        }
        let program = gl.program(VS, FS_PLAIN)?;
        unsafe {
            (gl.glViewport)(0, 0, d.width as i32, d.height as i32);
            (gl.glUseProgram)(program);
            (gl.glUniform1i)(gl.uniform(program, "u_tex"), 0);
            (gl.glActiveTexture)(gl::TEXTURE0);
            (gl.glVertexAttribPointer)(0, 2, gl::FLOAT, 0, 0, QUAD.as_ptr() as *const c_void);
            (gl.glEnableVertexAttribArray)(0);
        }
        Ok(VideoRenderer { gl, target_texture, images, textures, program, retarget_each_frame: false })
    }

    pub fn draw(&self, index: u32) {
        let i = index as usize;
        unsafe {
            (self.gl.glBindTexture)(gl::TEXTURE_EXTERNAL_OES, self.textures[i]);
            if self.retarget_each_frame {
                (self.target_texture)(gl::TEXTURE_EXTERNAL_OES, self.images[i]);
            }
            (self.gl.glDrawArrays)(gl::TRIANGLE_STRIP, 0, 4);
        }
    }

    pub fn clear_black(&self) {
        unsafe {
            (self.gl.glClearColor)(0.0, 0.0, 0.0, 1.0);
            (self.gl.glClear)(gl::COLOR_BUFFER_BIT);
        }
    }

    #[allow(dead_code)]
    pub fn program(&self) -> u32 {
        self.program
    }
}

fn image_attrs(l: &CaptureLayout, fd: i32, w: u32, h: u32) -> Vec<i32> {
    let pitch = l.bytesperline as i32;
    let y_size = pitch * l.coded_height as i32;
    let mut a = vec![
        EGL_WIDTH, w as i32, EGL_HEIGHT, h as i32,
        EGL_LINUX_DRM_FOURCC_EXT, l.fourcc as i32,
        EGL_DMA_BUF_PLANE0_FD_EXT, fd, EGL_DMA_BUF_PLANE0_OFFSET_EXT, 0, EGL_DMA_BUF_PLANE0_PITCH_EXT, pitch,
    ];
    match l.fourcc {
        FMT_NV12 => a.extend_from_slice(&[
            EGL_DMA_BUF_PLANE1_FD_EXT, fd, EGL_DMA_BUF_PLANE1_OFFSET_EXT, y_size, EGL_DMA_BUF_PLANE1_PITCH_EXT, pitch,
        ]),
        FMT_YU12 => {
            let c_size = (pitch / 2) * (l.coded_height as i32 / 2);
            a.extend_from_slice(&[
                EGL_DMA_BUF_PLANE1_FD_EXT, fd, EGL_DMA_BUF_PLANE1_OFFSET_EXT, y_size, EGL_DMA_BUF_PLANE1_PITCH_EXT, pitch / 2,
                EGL_DMA_BUF_PLANE2_FD_EXT, fd, EGL_DMA_BUF_PLANE2_OFFSET_EXT, y_size + c_size, EGL_DMA_BUF_PLANE2_PITCH_EXT, pitch / 2,
            ]);
        }
        FMT_RGBA => {}
        _ => {}
    }
    if l.fourcc != FMT_RGBA {
        a.extend_from_slice(&[
            EGL_YUV_COLOR_SPACE_HINT_EXT, EGL_ITU_REC709_EXT,
            EGL_SAMPLE_RANGE_HINT_EXT, EGL_YUV_NARROW_RANGE_EXT,
        ]);
    }
    a.push(EGL_NONE);
    a
}
