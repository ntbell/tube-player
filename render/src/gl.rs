//! OpenGL ES 2.0 entry points used by the renderer.

use std::ffi::{c_char, CStr};

pub const COLOR_BUFFER_BIT: u32 = 0x4000;
pub const RENDERER: u32 = 0x1F01;
pub const VERSION: u32 = 0x1F02;

dl_table!(Gl, "libGLESv2.so.2", {
    fn glClearColor(f32, f32, f32, f32);
    fn glClear(u32);
    fn glViewport(i32, i32, i32, i32);
    fn glGetString(u32) -> *const c_char;
    fn glFinish();
});

impl Gl {
    pub fn string(&self, name: u32) -> String {
        unsafe {
            let s = (self.glGetString)(name);
            if s.is_null() { "?".into() } else { CStr::from_ptr(s).to_string_lossy().into_owned() }
        }
    }
}
