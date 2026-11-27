//! Decoded frames as GPU textures: each decoder buffer is imported once as an EGLImage (zero copy)
//! and exposed as an external texture that the effect shaders sample.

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
type DestroyImage = unsafe extern "C" fn(*mut c_void, *mut c_void) -> u32;
type TargetTexture = unsafe extern "C" fn(u32, *mut c_void);

/// Shared vertex shader: a fullscreen quad with v_uv = (0,0) at the top-left of the video.
pub const VS: &str = "
attribute vec2 a_pos;
varying vec2 v_uv;
void main() {
    v_uv = vec2(a_pos.x * 0.5 + 0.5, 0.5 - a_pos.y * 0.5);
    gl_Position = vec4(a_pos, 0.0, 1.0);
}";

pub static QUAD: [f32; 8] = [-1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0];

pub struct VideoTextures {
    gl: Gl,
    target_texture: TargetTexture,
    destroy_image: DestroyImage,
    dpy: *mut c_void,
    images: Vec<*mut c_void>,
    textures: Vec<u32>,
    /// Re-attach the image to its texture before every draw (needed if the driver caches a converted copy).
    pub retarget_each_frame: bool,
}

impl VideoTextures {
    pub fn new(d: &Display, layout: &CaptureLayout, width: u32, height: u32) -> Result<VideoTextures, String> {
        let gl = Gl::load()?;
        let create: CreateImage = unsafe { std::mem::transmute(d.proc_address("eglCreateImageKHR")?) };
        let target_texture: TargetTexture =
            unsafe { std::mem::transmute(d.proc_address("glEGLImageTargetTexture2DOES")?) };
        let destroy_image: DestroyImage = unsafe { std::mem::transmute(d.proc_address("eglDestroyImageKHR")?) };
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
        unsafe {
            (gl.glVertexAttribPointer)(0, 2, gl::FLOAT, 0, 0, QUAD.as_ptr() as *const c_void);
            (gl.glEnableVertexAttribArray)(0);
        }
        Ok(VideoTextures { gl, target_texture, destroy_image, dpy: d.dpy, images, textures, retarget_each_frame: false })
    }

    /// The external texture holding decoder buffer `index`.
    pub fn texture(&self, index: u32) -> u32 {
        let i = index as usize;
        if self.retarget_each_frame {
            unsafe {
                (self.gl.glBindTexture)(gl::TEXTURE_EXTERNAL_OES, self.textures[i]);
                (self.target_texture)(gl::TEXTURE_EXTERNAL_OES, self.images[i]);
            }
        }
        self.textures[i]
    }

    /// Frees the textures and images now (before the decoder replaces the buffers behind them).
    pub fn release(&mut self) {
        unsafe {
            if !self.textures.is_empty() {
                (self.gl.glDeleteTextures)(self.textures.len() as i32, self.textures.as_ptr());
            }
            for &img in &self.images {
                (self.destroy_image)(self.dpy, img);
            }
        }
        self.textures.clear();
        self.images.clear();
    }
}

impl Drop for VideoTextures {
    /// Frees the per-clip textures and images (the player runs for days, loading a clip a minute).
    fn drop(&mut self) {
        self.release();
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
