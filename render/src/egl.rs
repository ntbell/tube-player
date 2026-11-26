//! GBM + EGL: an OpenGL ES 2.0 context that renders into scanout buffers shown through KMS.

use std::ffi::{c_char, c_void, CStr, CString};
use std::ptr;

use crate::kms::{Kms, ModeWant};

const GBM_FORMAT_XRGB8888: u32 = 0x3432_5258; // fourcc "XR24"
const GBM_BO_USE_SCANOUT: u32 = 1 << 0;
const GBM_BO_USE_RENDERING: u32 = 1 << 2;

const EGL_PLATFORM_GBM_KHR: u32 = 0x31D7;
const EGL_OPENGL_ES_API: u32 = 0x30A0;
const EGL_SURFACE_TYPE: i32 = 0x3033;
const EGL_WINDOW_BIT: i32 = 0x0004;
const EGL_RED_SIZE: i32 = 0x3024;
const EGL_GREEN_SIZE: i32 = 0x3023;
const EGL_BLUE_SIZE: i32 = 0x3022;
const EGL_ALPHA_SIZE: i32 = 0x3021;
const EGL_RENDERABLE_TYPE: i32 = 0x3040;
const EGL_OPENGL_ES2_BIT: i32 = 0x0004;
const EGL_NATIVE_VISUAL_ID: i32 = 0x302E;
const EGL_CONTEXT_CLIENT_VERSION: i32 = 0x3098;
const EGL_NONE: i32 = 0x3038;
pub const EGL_EXTENSIONS: i32 = 0x3055;

#[repr(C)]
#[derive(Clone, Copy)]
pub union BoHandle {
    pub ptr: *mut c_void,
    pub s32: i32,
    pub u32_: u32,
    pub s64: i64,
    pub u64_: u64,
}

type P = *mut c_void;

dl_table!(GbmLib, "libgbm.so.1", {
    fn gbm_create_device(i32) -> P;
    fn gbm_surface_create(P, u32, u32, u32, u32) -> P;
    fn gbm_surface_lock_front_buffer(P) -> P;
    fn gbm_surface_release_buffer(P, P);
    fn gbm_bo_get_handle(P) -> BoHandle;
    fn gbm_bo_get_stride(P) -> u32;
});

dl_table!(EglLib, "libEGL.so.1", {
    fn eglGetPlatformDisplay(u32, P, *const isize) -> P;
    fn eglInitialize(P, *mut i32, *mut i32) -> u32;
    fn eglBindAPI(u32) -> u32;
    fn eglChooseConfig(P, *const i32, *mut P, i32, *mut i32) -> u32;
    fn eglGetConfigAttrib(P, P, i32, *mut i32) -> u32;
    fn eglCreateContext(P, P, P, *const i32) -> P;
    fn eglCreatePlatformWindowSurface(P, P, P, *const isize) -> P;
    fn eglMakeCurrent(P, P, P, P) -> u32;
    fn eglSwapBuffers(P, P) -> u32;
    fn eglGetError() -> i32;
    fn eglQueryString(P, i32) -> *const c_char;
    fn eglGetProcAddress(*const c_char) -> P;
});

pub struct Display {
    pub kms: Kms,
    gbm: GbmLib,
    pub egl: EglLib,
    gsurf: P,
    pub dpy: P,
    surf: P,
    prev_bo: P,
    fbs: Vec<(usize, u32)>,
    pub width: u32,
    pub height: u32,
}

fn egl_err(egl: &EglLib, what: &str) -> String {
    format!("{what} failed (EGL error 0x{:x})", unsafe { (egl.eglGetError)() })
}

impl Display {
    pub fn open(card: &str, want: Option<ModeWant>) -> Result<Display, String> {
        let kms = Kms::open(card, want)?;
        let gbm = GbmLib::load()?;
        let egl = EglLib::load()?;
        let (width, height) = (kms.mode.hdisplay as u32, kms.mode.vdisplay as u32);
        unsafe {
            let dev = (gbm.gbm_create_device)(kms.fd);
            if dev.is_null() {
                return Err("gbm_create_device failed".into());
            }
            let gsurf = (gbm.gbm_surface_create)(
                dev,
                width,
                height,
                GBM_FORMAT_XRGB8888,
                GBM_BO_USE_SCANOUT | GBM_BO_USE_RENDERING,
            );
            if gsurf.is_null() {
                return Err("gbm_surface_create failed".into());
            }
            let dpy = (egl.eglGetPlatformDisplay)(EGL_PLATFORM_GBM_KHR, dev, ptr::null());
            if dpy.is_null() {
                return Err(egl_err(&egl, "eglGetPlatformDisplay"));
            }
            let (mut maj, mut min) = (0, 0);
            if (egl.eglInitialize)(dpy, &mut maj, &mut min) == 0 {
                return Err(egl_err(&egl, "eglInitialize"));
            }
            if (egl.eglBindAPI)(EGL_OPENGL_ES_API) == 0 {
                return Err(egl_err(&egl, "eglBindAPI"));
            }
            let attrs = [
                EGL_SURFACE_TYPE, EGL_WINDOW_BIT,
                EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 0,
                EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
                EGL_NONE,
            ];
            let mut cfgs = [ptr::null_mut(); 64];
            let mut n = 0;
            if (egl.eglChooseConfig)(dpy, attrs.as_ptr(), cfgs.as_mut_ptr(), 64, &mut n) == 0 || n == 0 {
                return Err(egl_err(&egl, "eglChooseConfig"));
            }
            let cfg = cfgs[..n as usize]
                .iter()
                .copied()
                .find(|&c| {
                    let mut id = 0;
                    (egl.eglGetConfigAttrib)(dpy, c, EGL_NATIVE_VISUAL_ID, &mut id) != 0
                        && id as u32 == GBM_FORMAT_XRGB8888
                })
                .ok_or("no EGL config matches the XRGB8888 scanout format")?;
            let ctx_attrs = [EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE];
            let ctx = (egl.eglCreateContext)(dpy, cfg, ptr::null_mut(), ctx_attrs.as_ptr());
            if ctx.is_null() {
                return Err(egl_err(&egl, "eglCreateContext"));
            }
            let surf = (egl.eglCreatePlatformWindowSurface)(dpy, cfg, gsurf, ptr::null());
            if surf.is_null() {
                return Err(egl_err(&egl, "eglCreatePlatformWindowSurface"));
            }
            if (egl.eglMakeCurrent)(dpy, surf, surf, ctx) == 0 {
                return Err(egl_err(&egl, "eglMakeCurrent"));
            }
            Ok(Display { kms, gbm, egl, gsurf, dpy, surf, prev_bo: ptr::null_mut(), fbs: Vec::new(), width, height })
        }
    }

    /// Finishes the frame and shows it on the next vblank (blocks until the flip happens).
    pub fn present(&mut self) -> Result<(), String> {
        unsafe {
            if (self.egl.eglSwapBuffers)(self.dpy, self.surf) == 0 {
                return Err(egl_err(&self.egl, "eglSwapBuffers"));
            }
            let bo = (self.gbm.gbm_surface_lock_front_buffer)(self.gsurf);
            if bo.is_null() {
                return Err("gbm_surface_lock_front_buffer failed".into());
            }
            let fb = match self.fbs.iter().find(|(b, _)| *b == bo as usize) {
                Some(&(_, fb)) => fb,
                None => {
                    let handle = (self.gbm.gbm_bo_get_handle)(bo).u32_;
                    let stride = (self.gbm.gbm_bo_get_stride)(bo);
                    let fb = self.kms.add_fb(self.width, self.height, stride, handle)?;
                    self.fbs.push((bo as usize, fb));
                    fb
                }
            };
            let shown = self.kms.show(fb);
            if !self.prev_bo.is_null() {
                (self.gbm.gbm_surface_release_buffer)(self.gsurf, self.prev_bo);
            }
            self.prev_bo = bo;
            shown
        }
    }

    pub fn extensions(&self) -> String {
        unsafe {
            let s = (self.egl.eglQueryString)(self.dpy, EGL_EXTENSIONS);
            if s.is_null() { String::new() } else { CStr::from_ptr(s).to_string_lossy().into_owned() }
        }
    }

    /// Looks up an extension function (e.g. glEGLImageTargetTexture2DOES).
    #[allow(dead_code)]
    pub fn proc_address(&self, name: &str) -> Result<P, String> {
        let c = CString::new(name).unwrap();
        let p = unsafe { (self.egl.eglGetProcAddress)(c.as_ptr()) };
        if p.is_null() { Err(format!("{name} is not available")) } else { Ok(p) }
    }
}
