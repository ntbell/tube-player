//! Stateful V4L2 memory-to-memory H.264 decoder (bcm2835-codec on the Pi), multi-planar API.
//! Bitstream goes in through mmap'd OUTPUT buffers; decoded frames come back in CAPTURE buffers
//! that are exported as dma-bufs so the GPU can read them without a copy.

use std::ffi::{c_int, c_ulong, c_void};
use std::fs::{File, OpenOptions};
use std::io;
use std::os::fd::{AsRawFd, RawFd};
use std::os::unix::fs::OpenOptionsExt;

pub const fn fourcc(s: &[u8; 4]) -> u32 {
    (s[0] as u32) | (s[1] as u32) << 8 | (s[2] as u32) << 16 | (s[3] as u32) << 24
}
pub const FMT_H264: u32 = fourcc(b"H264");
pub const FMT_NV12: u32 = fourcc(b"NV12");
pub const FMT_YU12: u32 = fourcc(b"YU12");
pub const FMT_RGBA: u32 = fourcc(b"AB24");

const OUTPUT: u32 = 10; // V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE
const CAPTURE: u32 = 9; // V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE
const MEMORY_MMAP: u32 = 1;
const FIELD_NONE: u32 = 1;
const EVENT_SOURCE_CHANGE: u32 = 5;
const CID_MIN_BUFFERS_FOR_CAPTURE: u32 = 0x0098_0927;
const BUF_FLAG_ERROR: u32 = 0x40;
const O_NONBLOCK: c_int = 0o4000;
const O_CLOEXEC: u32 = 0o2_000_000;

#[repr(C)]
#[derive(Clone, Copy)]
struct PlanePixFormat {
    sizeimage: u32,
    bytesperline: u32,
    reserved: [u16; 6],
}

#[repr(C, packed)]
#[derive(Clone, Copy)]
struct PixFormatMplane {
    width: u32,
    height: u32,
    pixelformat: u32,
    field: u32,
    colorspace: u32,
    plane_fmt: [PlanePixFormat; 8],
    num_planes: u8,
    flags: u8,
    ycbcr_enc: u8,
    quantization: u8,
    xfer_func: u8,
    reserved: [u8; 7],
}

#[repr(C)]
union FormatUnion {
    pix_mp: PixFormatMplane,
    raw: [u8; 200],
    _align: [u32; 50],
}

#[repr(C)]
struct Format {
    type_: u32,
    fmt: FormatUnion,
}

#[repr(C)]
struct RequestBuffers {
    count: u32,
    type_: u32,
    memory: u32,
    capabilities: u32,
    flags: u8,
    reserved: [u8; 3],
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Plane {
    bytesused: u32,
    length: u32,
    m: u32, // mem_offset / fd (unsigned long is 32-bit on the Pi)
    data_offset: u32,
    reserved: [u32; 11],
}

#[repr(C)]
struct Timeval {
    sec: i64,
    usec: i64,
}

#[repr(C)]
struct Buffer {
    index: u32,
    type_: u32,
    bytesused: u32,
    flags: u32,
    field: u32,
    timestamp: Timeval,
    timecode: [u32; 4],
    sequence: u32,
    memory: u32,
    planes: *mut Plane,
    length: u32,
    reserved2: u32,
    request_fd: i32,
}

#[repr(C)]
struct ExportBuffer {
    type_: u32,
    index: u32,
    plane: u32,
    flags: u32,
    fd: i32,
    reserved: [u32; 11],
}

#[repr(C)]
struct EventSubscription {
    type_: u32,
    id: u32,
    flags: u32,
    reserved: [u32; 5],
}

#[repr(C)]
union EventData {
    data: [u8; 64],
    _align: i64,
}

#[repr(C)]
struct Timespec {
    sec: i64,
    nsec: i64,
}

#[repr(C)]
struct Event {
    type_: u32,
    u: EventData,
    pending: u32,
    sequence: u32,
    timestamp: Timespec,
    id: u32,
    reserved: [u32; 8],
}

#[repr(C)]
struct Control {
    id: u32,
    value: i32,
}

const fn ioc(dir: u32, nr: u32, size: usize) -> c_ulong {
    ((dir << 30) | ((size as u32) << 16) | ((b'V' as u32) << 8) | nr) as c_ulong
}
const R: u32 = 2;
const W: u32 = 1;
const RW: u32 = 3;
const G_FMT: c_ulong = ioc(RW, 4, std::mem::size_of::<Format>());
const S_FMT: c_ulong = ioc(RW, 5, std::mem::size_of::<Format>());
const REQBUFS: c_ulong = ioc(RW, 8, std::mem::size_of::<RequestBuffers>());
const QUERYBUF: c_ulong = ioc(RW, 9, std::mem::size_of::<Buffer>());
const QBUF: c_ulong = ioc(RW, 15, std::mem::size_of::<Buffer>());
const EXPBUF: c_ulong = ioc(RW, 16, std::mem::size_of::<ExportBuffer>());
const DQBUF: c_ulong = ioc(RW, 17, std::mem::size_of::<Buffer>());
const STREAMON: c_ulong = ioc(W, 18, std::mem::size_of::<c_int>());
const STREAMOFF: c_ulong = ioc(W, 19, std::mem::size_of::<c_int>());
const G_CTRL: c_ulong = ioc(RW, 27, std::mem::size_of::<Control>());
const DQEVENT: c_ulong = ioc(R, 89, std::mem::size_of::<Event>());
const SUBSCRIBE_EVENT: c_ulong = ioc(W, 90, std::mem::size_of::<EventSubscription>());

extern "C" {
    fn ioctl(fd: c_int, req: c_ulong, ...) -> c_int;
    fn mmap64(addr: *mut c_void, len: usize, prot: c_int, flags: c_int, fd: c_int, off: i64) -> *mut c_void;
    fn munmap(addr: *mut c_void, len: usize) -> c_int;
    fn close(fd: c_int) -> c_int;
}

fn xioctl<T>(fd: RawFd, req: c_ulong, arg: *mut T) -> io::Result<()> {
    loop {
        if unsafe { ioctl(fd, req, arg) } == -1 {
            let e = io::Error::last_os_error();
            if e.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            return Err(e);
        }
        return Ok(());
    }
}

fn err(what: &str, e: io::Error) -> String {
    format!("decoder {what}: {e}")
}

fn zeroed<T>() -> T {
    unsafe { std::mem::zeroed() }
}

fn blank_buffer(type_: u32, index: u32, plane: &mut Plane) -> Buffer {
    let mut b: Buffer = zeroed();
    b.type_ = type_;
    b.memory = MEMORY_MMAP;
    b.index = index;
    b.planes = plane;
    b.length = 1;
    b
}

/// A decoded frame waiting in a CAPTURE buffer.
#[derive(Clone, Copy, Debug)]
pub struct Frame {
    pub index: u32,
    pub ts_us: i64,
}

/// Layout of the decoded frames, needed to import them into EGL.
pub struct CaptureLayout {
    pub fourcc: u32,
    /// Allocated height (the decoder pads to a multiple of 16).
    pub coded_height: u32,
    pub bytesperline: u32,
    pub dmabufs: Vec<RawFd>,
}

pub struct Decoder {
    file: File,
    fd: RawFd,
    out_maps: Vec<(*mut u8, usize)>,
    out_free: Vec<u32>,
    pub layout: CaptureLayout,
}

impl Decoder {
    /// Opens the decoder for a `width`x`height` H.264 stream producing frames in `cap_fourcc`.
    pub fn open(dev: &str, width: u32, height: u32, cap_fourcc: u32) -> Result<Decoder, String> {
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .custom_flags(O_NONBLOCK)
            .open(dev)
            .map_err(|e| format!("can't open {dev}: {e}"))?;
        let fd = file.as_raw_fd();

        // Bitstream side.
        let mut f: Format = zeroed();
        f.type_ = OUTPUT;
        unsafe {
            let mut p = f.fmt.pix_mp;
            p.width = width;
            p.height = height;
            p.pixelformat = FMT_H264;
            p.field = FIELD_NONE;
            p.num_planes = 1;
            p.plane_fmt[0].sizeimage = 1 << 20;
            f.fmt.pix_mp = p;
        }
        xioctl(fd, S_FMT, &mut f).map_err(|e| err("S_FMT (H.264 input)", e))?;
        let out_maps = alloc_output(fd, 4)?;
        let out_free = (0..out_maps.len() as u32).rev().collect();

        // Frame side.
        let mut f: Format = zeroed();
        f.type_ = CAPTURE;
        unsafe {
            let mut p = f.fmt.pix_mp;
            p.width = width;
            p.height = height;
            p.pixelformat = cap_fourcc;
            p.field = FIELD_NONE;
            p.num_planes = 1;
            f.fmt.pix_mp = p;
        }
        xioctl(fd, S_FMT, &mut f).map_err(|e| err("S_FMT (frames)", e))?;
        let p = unsafe { f.fmt.pix_mp };
        let got = p.pixelformat;
        if got != cap_fourcc {
            return Err(format!("decoder can't output {:?}", std::str::from_utf8(&cap_fourcc.to_le_bytes())));
        }
        let (coded_height, bytesperline) = (p.height, p.plane_fmt[0].bytesperline);

        let mut ctrl = Control { id: CID_MIN_BUFFERS_FOR_CAPTURE, value: 0 };
        let min = if xioctl(fd, G_CTRL, &mut ctrl).is_ok() { ctrl.value.max(1) as u32 } else { 4 };
        // Extra buffers: one on screen, one being drawn, a couple decoded ahead.
        let dmabufs = alloc_capture(fd, min + 4)?;

        let mut sub: EventSubscription = zeroed();
        sub.type_ = EVENT_SOURCE_CHANGE;
        let _ = xioctl(fd, SUBSCRIBE_EVENT, &mut sub);

        let mut t = OUTPUT as c_int;
        xioctl(fd, STREAMON, &mut t).map_err(|e| err("STREAMON (input)", e))?;
        let mut d = Decoder {
            file,
            fd,
            out_maps,
            out_free,
            layout: CaptureLayout { fourcc: cap_fourcc, coded_height, bytesperline, dmabufs },
        };
        for i in 0..d.layout.dmabufs.len() as u32 {
            d.queue_frame(i)?;
        }
        let mut t = CAPTURE as c_int;
        xioctl(fd, STREAMON, &mut t).map_err(|e| err("STREAMON (frames)", e))?;
        Ok(d)
    }

    pub fn fd(&self) -> RawFd {
        self.fd
    }

    /// An input buffer the decoder has finished with, if any.
    pub fn free_input(&mut self) -> Result<Option<u32>, String> {
        loop {
            let mut plane: Plane = zeroed();
            let mut b = blank_buffer(OUTPUT, 0, &mut plane);
            match xioctl(self.fd, DQBUF, &mut b) {
                Ok(()) => self.out_free.push(b.index),
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) => return Err(err("DQBUF (input)", e)),
            }
        }
        Ok(self.out_free.pop())
    }

    pub fn input_buf(&mut self, i: u32) -> &mut [u8] {
        let (p, len) = self.out_maps[i as usize];
        unsafe { std::slice::from_raw_parts_mut(p, len) }
    }

    pub fn queue_input(&mut self, i: u32, len: usize, ts_us: i64) -> Result<(), String> {
        let mut plane: Plane = zeroed();
        plane.bytesused = len as u32;
        plane.length = self.out_maps[i as usize].1 as u32;
        let mut b = blank_buffer(OUTPUT, i, &mut plane);
        b.field = FIELD_NONE;
        b.timestamp = Timeval { sec: ts_us.div_euclid(1_000_000), usec: ts_us.rem_euclid(1_000_000) };
        xioctl(self.fd, QBUF, &mut b).map_err(|e| err("QBUF (input)", e))
    }

    /// A decoded frame, if one is ready. Frames with decode errors are recycled and skipped.
    pub fn next_frame(&mut self) -> Result<Option<Frame>, String> {
        loop {
            let mut plane: Plane = zeroed();
            let mut b = blank_buffer(CAPTURE, 0, &mut plane);
            match xioctl(self.fd, DQBUF, &mut b) {
                Ok(()) => {
                    if b.flags & BUF_FLAG_ERROR != 0 || plane.bytesused == 0 {
                        self.queue_frame(b.index)?;
                        continue;
                    }
                    let ts_us = b.timestamp.sec * 1_000_000 + b.timestamp.usec;
                    return Ok(Some(Frame { index: b.index, ts_us }));
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => return Ok(None),
                Err(e) => return Err(err("DQBUF (frames)", e)),
            }
        }
    }

    /// Gives a frame buffer back to the decoder once it is no longer on screen.
    pub fn queue_frame(&mut self, i: u32) -> Result<(), String> {
        let mut plane: Plane = zeroed();
        let mut b = blank_buffer(CAPTURE, i, &mut plane);
        xioctl(self.fd, QBUF, &mut b).map_err(|e| err("QBUF (frames)", e))
    }

    /// Drains pending events; returns true if the decoder reported a source change.
    pub fn take_events(&mut self) -> bool {
        let mut changed = false;
        loop {
            let mut ev: Event = zeroed();
            if xioctl(self.fd, DQEVENT, &mut ev).is_err() {
                return changed;
            }
            if ev.type_ == EVENT_SOURCE_CHANGE {
                changed = true;
            }
        }
    }
}

impl Drop for Decoder {
    fn drop(&mut self) {
        unsafe {
            let mut t = OUTPUT as c_int;
            let _ = xioctl(self.fd, STREAMOFF, &mut t);
            let mut t = CAPTURE as c_int;
            let _ = xioctl(self.fd, STREAMOFF, &mut t);
            for &(p, len) in &self.out_maps {
                munmap(p as *mut c_void, len);
            }
            for &fd in &self.layout.dmabufs {
                close(fd);
            }
        }
        let _ = &self.file;
    }
}

fn alloc_output(fd: RawFd, count: u32) -> Result<Vec<(*mut u8, usize)>, String> {
    let mut rb = RequestBuffers { count, type_: OUTPUT, memory: MEMORY_MMAP, capabilities: 0, flags: 0, reserved: [0; 3] };
    xioctl(fd, REQBUFS, &mut rb).map_err(|e| err("REQBUFS (input)", e))?;
    let mut maps = Vec::new();
    for i in 0..rb.count {
        let mut plane: Plane = zeroed();
        let mut b = blank_buffer(OUTPUT, i, &mut plane);
        xioctl(fd, QUERYBUF, &mut b).map_err(|e| err("QUERYBUF (input)", e))?;
        let len = plane.length as usize;
        let p = unsafe { mmap64(std::ptr::null_mut(), len, 3, 1, fd, plane.m as i64) };
        if p as isize == -1 {
            return Err(err("mmap (input)", io::Error::last_os_error()));
        }
        maps.push((p as *mut u8, len));
    }
    Ok(maps)
}

fn alloc_capture(fd: RawFd, count: u32) -> Result<Vec<RawFd>, String> {
    let mut rb = RequestBuffers { count, type_: CAPTURE, memory: MEMORY_MMAP, capabilities: 0, flags: 0, reserved: [0; 3] };
    xioctl(fd, REQBUFS, &mut rb).map_err(|e| err("REQBUFS (frames)", e))?;
    let mut fds = Vec::new();
    for i in 0..rb.count {
        let mut ex: ExportBuffer = zeroed();
        ex.type_ = CAPTURE;
        ex.index = i;
        ex.flags = O_CLOEXEC;
        xioctl(fd, EXPBUF, &mut ex).map_err(|e| err("EXPBUF (frames as dma-buf)", e))?;
        fds.push(ex.fd);
    }
    Ok(fds)
}
