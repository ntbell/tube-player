//! Runtime loading of the system graphics libraries (libdrm, libgbm, libEGL, libGLESv2).
//! Loading them with dlopen means the binary links only against glibc, so it can be
//! cross-compiled on any machine without a copy of the Pi's libraries.

use std::ffi::{c_char, c_int, c_void, CStr, CString};

extern "C" {
    fn dlopen(filename: *const c_char, flags: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
    fn dlerror() -> *const c_char;
}

const RTLD_NOW: c_int = 2;

pub fn open(lib: &str) -> Result<*mut c_void, String> {
    let name = CString::new(lib).unwrap();
    let h = unsafe { dlopen(name.as_ptr(), RTLD_NOW) };
    if h.is_null() {
        Err(format!("can't load {lib}: {}", last_error()))
    } else {
        Ok(h)
    }
}

pub fn sym(handle: *mut c_void, name: &str) -> Result<*mut c_void, String> {
    let c = CString::new(name).unwrap();
    let p = unsafe { dlsym(handle, c.as_ptr()) };
    if p.is_null() {
        Err(format!("missing symbol {name}: {}", last_error()))
    } else {
        Ok(p)
    }
}

fn last_error() -> String {
    unsafe {
        let e = dlerror();
        if e.is_null() {
            "unknown error".into()
        } else {
            CStr::from_ptr(e).to_string_lossy().into_owned()
        }
    }
}

/// Declares a struct of C function pointers loaded from one shared library.
macro_rules! dl_table {
    ($name:ident, $lib:expr, { $( fn $f:ident ( $($arg:ty),* $(,)? ) $(-> $ret:ty)? ; )* }) => {
        #[allow(non_snake_case, dead_code)]
        pub struct $name { $( pub $f: unsafe extern "C" fn($($arg),*) $(-> $ret)?, )* }
        impl $name {
            pub fn load() -> Result<Self, String> {
                let h = $crate::dl::open($lib)?;
                #[allow(clippy::missing_transmute_annotations)]
                unsafe { Ok($name { $( $f: std::mem::transmute($crate::dl::sym(h, stringify!($f))?), )* }) }
            }
        }
    };
}
