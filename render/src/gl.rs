//! OpenGL ES 2.0 entry points and small helpers used by the renderer.

use std::ffi::{c_char, c_void, CStr, CString};

pub const COLOR_BUFFER_BIT: u32 = 0x4000;
pub const RENDERER: u32 = 0x1F01;
pub const VERSION: u32 = 0x1F02;
pub const FRAGMENT_SHADER: u32 = 0x8B30;
pub const VERTEX_SHADER: u32 = 0x8B31;
pub const COMPILE_STATUS: u32 = 0x8B81;
pub const LINK_STATUS: u32 = 0x8B82;
pub const TEXTURE_EXTERNAL_OES: u32 = 0x8D65;
pub const TEXTURE_MIN_FILTER: u32 = 0x2801;
pub const TEXTURE_MAG_FILTER: u32 = 0x2800;
pub const TEXTURE_WRAP_S: u32 = 0x2802;
pub const TEXTURE_WRAP_T: u32 = 0x2803;
pub const LINEAR: i32 = 0x2601;
pub const CLAMP_TO_EDGE: i32 = 0x812F;
pub const FLOAT: u32 = 0x1406;
pub const TRIANGLE_STRIP: u32 = 0x0005;
pub const TEXTURE0: u32 = 0x84C0;
pub const TEXTURE1: u32 = 0x84C1;
pub const TEXTURE_2D: u32 = 0x0DE1;
pub const FRAMEBUFFER: u32 = 0x8D40;
pub const COLOR_ATTACHMENT0: u32 = 0x8CE0;
pub const FRAMEBUFFER_COMPLETE: u32 = 0x8CD5;
pub const RGBA: u32 = 0x1908;
pub const UNSIGNED_BYTE: u32 = 0x1401;
pub const NEAREST: i32 = 0x2600;
pub const BLEND: u32 = 0x0BE2;
pub const SRC_ALPHA: u32 = 0x0302;
pub const ONE_MINUS_SRC_ALPHA: u32 = 0x0303;

dl_table!(Gl, "libGLESv2.so.2", {
    fn glClearColor(f32, f32, f32, f32);
    fn glClear(u32);
    fn glViewport(i32, i32, i32, i32);
    fn glGetString(u32) -> *const c_char;
    fn glFinish();
    fn glCreateShader(u32) -> u32;
    fn glShaderSource(u32, i32, *const *const c_char, *const i32);
    fn glCompileShader(u32);
    fn glGetShaderiv(u32, u32, *mut i32);
    fn glGetShaderInfoLog(u32, i32, *mut i32, *mut c_char);
    fn glDeleteShader(u32);
    fn glCreateProgram() -> u32;
    fn glAttachShader(u32, u32);
    fn glBindAttribLocation(u32, u32, *const c_char);
    fn glLinkProgram(u32);
    fn glGetProgramiv(u32, u32, *mut i32);
    fn glGetProgramInfoLog(u32, i32, *mut i32, *mut c_char);
    fn glUseProgram(u32);
    fn glGetUniformLocation(u32, *const c_char) -> i32;
    fn glUniform1i(i32, i32);
    fn glUniform1f(i32, f32);
    fn glUniform2f(i32, f32, f32);
    fn glUniform4f(i32, f32, f32, f32, f32);
    fn glEnable(u32);
    fn glDisable(u32);
    fn glBlendFunc(u32, u32);
    fn glGenTextures(i32, *mut u32);
    fn glDeleteTextures(i32, *const u32);
    fn glBindTexture(u32, u32);
    fn glActiveTexture(u32);
    fn glTexParameteri(u32, u32, i32);
    fn glVertexAttribPointer(u32, i32, u32, u8, i32, *const c_void);
    fn glEnableVertexAttribArray(u32);
    fn glDrawArrays(u32, i32, i32);
    fn glTexImage2D(u32, i32, i32, i32, i32, i32, u32, u32, *const c_void);
    fn glGenFramebuffers(i32, *mut u32);
    fn glBindFramebuffer(u32, u32);
    fn glFramebufferTexture2D(u32, u32, u32, u32, i32);
    fn glCheckFramebufferStatus(u32) -> u32;
});

impl Gl {
    pub fn string(&self, name: u32) -> String {
        unsafe {
            let s = (self.glGetString)(name);
            if s.is_null() { "?".into() } else { CStr::from_ptr(s).to_string_lossy().into_owned() }
        }
    }

    fn shader(&self, kind: u32, src: &str) -> Result<u32, String> {
        unsafe {
            let s = (self.glCreateShader)(kind);
            let c = CString::new(src).unwrap();
            let p = c.as_ptr();
            (self.glShaderSource)(s, 1, &p, std::ptr::null());
            (self.glCompileShader)(s);
            let mut ok = 0;
            (self.glGetShaderiv)(s, COMPILE_STATUS, &mut ok);
            if ok == 0 {
                let mut log = vec![0u8; 2048];
                let mut n = 0;
                (self.glGetShaderInfoLog)(s, log.len() as i32, &mut n, log.as_mut_ptr() as *mut c_char);
                (self.glDeleteShader)(s);
                return Err(String::from_utf8_lossy(&log[..n.max(0) as usize]).into_owned());
            }
            Ok(s)
        }
    }

    /// Compiles and links a program; attribute 0 is bound to `a_pos`.
    pub fn program(&self, vs: &str, fs: &str) -> Result<u32, String> {
        let v = self.shader(VERTEX_SHADER, vs).map_err(|e| format!("vertex shader: {e}"))?;
        let f = self.shader(FRAGMENT_SHADER, fs).map_err(|e| format!("fragment shader: {e}"))?;
        unsafe {
            let p = (self.glCreateProgram)();
            (self.glAttachShader)(p, v);
            (self.glAttachShader)(p, f);
            let name = CString::new("a_pos").unwrap();
            (self.glBindAttribLocation)(p, 0, name.as_ptr());
            (self.glLinkProgram)(p);
            (self.glDeleteShader)(v);
            (self.glDeleteShader)(f);
            let mut ok = 0;
            (self.glGetProgramiv)(p, LINK_STATUS, &mut ok);
            if ok == 0 {
                let mut log = vec![0u8; 2048];
                let mut n = 0;
                (self.glGetProgramInfoLog)(p, log.len() as i32, &mut n, log.as_mut_ptr() as *mut c_char);
                return Err(format!("link: {}", String::from_utf8_lossy(&log[..n.max(0) as usize])));
            }
            Ok(p)
        }
    }

    pub fn uniform(&self, prog: u32, name: &str) -> i32 {
        let c = CString::new(name).unwrap();
        unsafe { (self.glGetUniformLocation)(prog, c.as_ptr()) }
    }
}
