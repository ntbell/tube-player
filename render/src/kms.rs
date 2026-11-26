//! KMS: finds the connected screen, picks a mode, and shows framebuffers with vsynced page flips.

use std::cell::Cell;
use std::ffi::{c_char, c_int, c_void};
use std::fs::{File, OpenOptions};
use std::io;
use std::os::fd::{AsRawFd, RawFd};

use crate::sys;

const MODE_TYPE_PREFERRED: u32 = 1 << 3;
const PAGE_FLIP_EVENT: u32 = 1;
const CONNECTED: c_int = 1;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct ModeInfo {
    pub clock: u32,
    pub hdisplay: u16,
    pub hsync_start: u16,
    pub hsync_end: u16,
    pub htotal: u16,
    pub hskew: u16,
    pub vdisplay: u16,
    pub vsync_start: u16,
    pub vsync_end: u16,
    pub vtotal: u16,
    pub vscan: u16,
    pub vrefresh: u32,
    pub flags: u32,
    pub type_: u32,
    pub name: [c_char; 32],
}

impl ModeInfo {
    pub fn label(&self) -> String {
        format!("{}x{}@{}", self.hdisplay, self.vdisplay, self.vrefresh)
    }
    pub fn preferred(&self) -> bool {
        self.type_ & MODE_TYPE_PREFERRED != 0
    }
}

#[repr(C)]
pub struct Res {
    count_fbs: c_int,
    fbs: *mut u32,
    count_crtcs: c_int,
    crtcs: *mut u32,
    count_connectors: c_int,
    connectors: *mut u32,
    count_encoders: c_int,
    encoders: *mut u32,
    min_width: u32,
    max_width: u32,
    min_height: u32,
    max_height: u32,
}

#[repr(C)]
pub struct Connector {
    connector_id: u32,
    encoder_id: u32,
    connector_type: u32,
    connector_type_id: u32,
    connection: c_int,
    mm_width: u32,
    mm_height: u32,
    subpixel: c_int,
    count_modes: c_int,
    modes: *mut ModeInfo,
    count_props: c_int,
    props: *mut u32,
    prop_values: *mut u64,
    count_encoders: c_int,
    encoders: *mut u32,
}

#[repr(C)]
pub struct Encoder {
    encoder_id: u32,
    encoder_type: u32,
    crtc_id: u32,
    possible_crtcs: u32,
    possible_clones: u32,
}

type FlipHandler = extern "C" fn(c_int, u32, u32, u32, *mut c_void);

#[repr(C)]
pub struct EventContext {
    version: c_int,
    vblank_handler: Option<FlipHandler>,
    page_flip_handler: Option<FlipHandler>,
}

dl_table!(DrmLib, "libdrm.so.2", {
    fn drmModeGetResources(c_int) -> *mut Res;
    fn drmModeFreeResources(*mut Res);
    fn drmModeGetConnector(c_int, u32) -> *mut Connector;
    fn drmModeFreeConnector(*mut Connector);
    fn drmModeGetEncoder(c_int, u32) -> *mut Encoder;
    fn drmModeFreeEncoder(*mut Encoder);
    fn drmModeAddFB(c_int, u32, u32, u8, u8, u32, u32, *mut u32) -> c_int;
    fn drmModeRmFB(c_int, u32) -> c_int;
    fn drmModeSetCrtc(c_int, u32, u32, u32, u32, *mut u32, c_int, *mut ModeInfo) -> c_int;
    fn drmModePageFlip(c_int, u32, u32, u32, *mut c_void) -> c_int;
    fn drmHandleEvent(c_int, *mut EventContext) -> c_int;
});

/// A requested mode: width, height and optionally the refresh rate.
#[derive(Clone, Copy, Debug)]
pub struct ModeWant {
    pub w: u16,
    pub h: u16,
    pub hz: Option<u32>,
}

impl ModeWant {
    /// Parses "800x600" or "800x600@60".
    pub fn parse(s: &str) -> Option<ModeWant> {
        let (size, hz) = match s.split_once('@') {
            Some((a, b)) => (a, Some(b.parse().ok()?)),
            None => (s, None),
        };
        let (w, h) = size.split_once('x')?;
        Some(ModeWant { w: w.parse().ok()?, h: h.parse().ok()?, hz })
    }
}

pub struct Kms {
    drm: DrmLib,
    _file: File,
    pub fd: RawFd,
    connector_id: u32,
    crtc_id: u32,
    pub mode: ModeInfo,
    pub modes: Vec<ModeInfo>,
    crtc_set: bool,
    /// The display controller is switched off: no signal, so most screens turn their backlight off.
    off: bool,
}

impl Kms {
    /// Switches the video signal off (frames shown meanwhile are dropped) or back on (the next frame
    /// sets the mode again).
    pub fn set_power(&mut self, on: bool) -> Result<(), String> {
        if on == !self.off {
            return Ok(());
        }
        if !on {
            let r = unsafe {
                (self.drm.drmModeSetCrtc)(self.fd, self.crtc_id, 0, 0, 0, std::ptr::null_mut(), 0, std::ptr::null_mut())
            };
            if r != 0 {
                return Err(format!("couldn't switch the screen off: {}", io::Error::last_os_error()));
            }
            self.crtc_set = false;
        }
        self.off = !on;
        Ok(())
    }

    pub fn is_on(&self) -> bool {
        !self.off
    }

    pub fn open(path: &str, want: Option<ModeWant>) -> Result<Kms, String> {
        let drm = DrmLib::load()?;
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .open(path)
            .map_err(|e| format!("can't open {path}: {e}"))?;
        let fd = file.as_raw_fd();
        let (connector_id, crtc_id, modes) = unsafe { find_screen(&drm, fd) }
            .ok_or_else(|| format!("no connected screen on {path} (is the HDMI cable plugged in?)"))?;
        if crtc_id == 0 {
            return Err("found a screen but no display controller to drive it".into());
        }
        let mode = pick_mode(&modes, want)?;
        Ok(Kms { drm, _file: file, fd, connector_id, crtc_id, mode, modes, crtc_set: false, off: false })
    }

    /// Registers a buffer (XRGB8888) as a scanout framebuffer.
    pub fn add_fb(&self, w: u32, h: u32, stride: u32, handle: u32) -> Result<u32, String> {
        let mut id = 0;
        let r = unsafe { (self.drm.drmModeAddFB)(self.fd, w, h, 24, 32, stride, handle, &mut id) };
        if r != 0 {
            return Err(format!("drmModeAddFB failed: {}", io::Error::last_os_error()));
        }
        Ok(id)
    }

    /// Shows a framebuffer: sets the mode on the first call, then page-flips on vblank and waits for it.
    pub fn show(&mut self, fb: u32) -> Result<(), String> {
        if self.off {
            return Ok(());
        }
        unsafe {
            if !self.crtc_set {
                let mut conn = self.connector_id;
                let r = (self.drm.drmModeSetCrtc)(self.fd, self.crtc_id, fb, 0, 0, &mut conn, 1, &mut self.mode);
                if r != 0 {
                    return Err(format!("drmModeSetCrtc failed: {}", io::Error::last_os_error()));
                }
                self.crtc_set = true;
                return Ok(());
            }
            let done = Cell::new(false);
            let r = (self.drm.drmModePageFlip)(
                self.fd,
                self.crtc_id,
                fb,
                PAGE_FLIP_EVENT,
                &done as *const Cell<bool> as *mut c_void,
            );
            if r != 0 {
                return Err(format!("page flip failed: {}", io::Error::last_os_error()));
            }
            self.wait_flip(&done)
        }
    }

    fn wait_flip(&self, done: &Cell<bool>) -> Result<(), String> {
        extern "C" fn on_flip(_fd: c_int, _seq: u32, _sec: u32, _usec: u32, data: *mut c_void) {
            unsafe { (*(data as *const Cell<bool>)).set(true) }
        }
        let mut ctx = EventContext { version: 2, vblank_handler: None, page_flip_handler: Some(on_flip) };
        while !done.get() {
            let n = sys::poll(&mut [sys::pollfd(self.fd, sys::POLLIN)], 1000);
            if n < 0 {
                let e = io::Error::last_os_error();
                if e.kind() == io::ErrorKind::Interrupted {
                    continue;
                }
                return Err(format!("waiting for vblank: {e}"));
            }
            if n == 0 {
                return Err("timed out waiting for vblank".into());
            }
            unsafe { (self.drm.drmHandleEvent)(self.fd, &mut ctx) };
        }
        Ok(())
    }
}

unsafe fn slice<'a, T>(p: *const T, n: c_int) -> &'a [T] {
    if p.is_null() || n <= 0 {
        &[]
    } else {
        std::slice::from_raw_parts(p, n as usize)
    }
}

/// Returns (connector, crtc, modes) for the first connected screen.
unsafe fn find_screen(drm: &DrmLib, fd: RawFd) -> Option<(u32, u32, Vec<ModeInfo>)> {
    let res = (drm.drmModeGetResources)(fd);
    if res.is_null() {
        return None;
    }
    let crtcs = slice((*res).crtcs, (*res).count_crtcs).to_vec();
    let conns = slice((*res).connectors, (*res).count_connectors).to_vec();
    (drm.drmModeFreeResources)(res);

    for cid in conns {
        let c = (drm.drmModeGetConnector)(fd, cid);
        if c.is_null() {
            continue;
        }
        if (*c).connection != CONNECTED || (*c).count_modes <= 0 {
            (drm.drmModeFreeConnector)(c);
            continue;
        }
        let modes = slice((*c).modes, (*c).count_modes).to_vec();
        let mut crtc = 0;
        if (*c).encoder_id != 0 {
            let e = (drm.drmModeGetEncoder)(fd, (*c).encoder_id);
            if !e.is_null() {
                crtc = (*e).crtc_id;
                (drm.drmModeFreeEncoder)(e);
            }
        }
        if crtc == 0 {
            'search: for &eid in slice((*c).encoders, (*c).count_encoders) {
                let e = (drm.drmModeGetEncoder)(fd, eid);
                if e.is_null() {
                    continue;
                }
                let possible = (*e).possible_crtcs;
                (drm.drmModeFreeEncoder)(e);
                for (i, &id) in crtcs.iter().enumerate() {
                    if possible & (1 << i) != 0 {
                        crtc = id;
                        break 'search;
                    }
                }
            }
        }
        (drm.drmModeFreeConnector)(c);
        return Some((cid, crtc, modes));
    }
    None
}

fn pick_mode(modes: &[ModeInfo], want: Option<ModeWant>) -> Result<ModeInfo, String> {
    if let Some(w) = want {
        return modes
            .iter()
            .find(|m| m.hdisplay == w.w && m.vdisplay == w.h && w.hz.map_or(true, |hz| m.vrefresh == hz))
            .copied()
            .ok_or_else(|| {
                let all: Vec<String> = modes.iter().map(|m| m.label()).collect();
                format!("the screen has no {}x{} mode; it offers: {}", w.w, w.h, all.join(", "))
            });
    }
    // Clips are converted to 800x600, so that mode needs no scaling at all. This screen marks no
    // preferred mode, and falling back to the first one meant rendering 1920x1080 (4.3x the pixels).
    Ok(*modes
        .iter()
        .find(|m| m.hdisplay == 800 && m.vdisplay == 600 && m.vrefresh == 60)
        .or_else(|| modes.iter().find(|m| m.preferred()))
        .unwrap_or(&modes[0]))
}

