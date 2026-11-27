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
const CID_MIN_BUFFERS_FOR_CAPTURE: u32 = 0x0098_0927;
const BUF_FLAG_ERROR: u32 = 0x40;
const BUF_FLAG_LAST: u32 = 0x0010_0000;
const EPIPE: i32 = 32;
/// Upper limit on frame buffers (RGBA 800x608 is ~1.9 MB each; the Zero has 256 MB of CMA).
const MAX_CAPTURE: u32 = 24;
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
struct Control {
    id: u32,
    value: i32,
}

const fn ioc(dir: u32, nr: u32, size: usize) -> c_ulong {
    ((dir << 30) | ((size as u32) << 16) | ((b'V' as u32) << 8) | nr) as c_ulong
}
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
    /// The decoder has read the stream's headers and wants its frame buffers set up again
    /// (typically more of them, for streams that don't say how few frames they need).
    pub changed: bool,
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
        let dmabufs = alloc_capture(fd, capture_count(fd))?;

        let mut t = OUTPUT as c_int;
        xioctl(fd, STREAMON, &mut t).map_err(|e| err("STREAMON (input)", e))?;
        let mut d = Decoder {
            file,
            fd,
            out_maps,
            out_free,
            layout: CaptureLayout { fourcc: cap_fourcc, coded_height, bytesperline, dmabufs },
            changed: false,
        };
        d.start_capture()?;
        Ok(d)
    }

    fn start_capture(&mut self) -> Result<(), String> {
        for i in 0..self.layout.dmabufs.len() as u32 {
            self.queue_frame(i)?;
        }
        let mut t = CAPTURE as c_int;
        xioctl(self.fd, STREAMON, &mut t).map_err(|e| err("STREAMON (frames)", e))
    }

    /// Sets the frame buffers up again after `changed` (V4L2 "dynamic resolution change"): stops the
    /// frame side, frees its buffers, reads the format and buffer count the stream needs, and restarts.
    /// Queued bitstream is kept. Every texture made from the old buffers must be gone first.
    pub fn reconfigure(&mut self) -> Result<(), String> {
        let fd = self.fd;
        let mut t = CAPTURE as c_int;
        xioctl(fd, STREAMOFF, &mut t).map_err(|e| err("STREAMOFF (frames)", e))?;
        for &b in &self.layout.dmabufs {
            unsafe { close(b) };
        }
        self.layout.dmabufs.clear();
        let mut rb = RequestBuffers { count: 0, type_: CAPTURE, memory: MEMORY_MMAP, capabilities: 0, flags: 0, reserved: [0; 3] };
        xioctl(fd, REQBUFS, &mut rb).map_err(|e| err("REQBUFS 0 (frames)", e))?;

        let mut f: Format = zeroed();
        f.type_ = CAPTURE;
        xioctl(fd, G_FMT, &mut f).map_err(|e| err("G_FMT (frames)", e))?;
        unsafe {
            // The format resets to the decoder's default for the new stream: ask for ours again.
            let mut p = f.fmt.pix_mp;
            p.pixelformat = self.layout.fourcc;
            p.num_planes = 1;
            p.plane_fmt[0].bytesperline = 0;
            p.plane_fmt[0].sizeimage = 0;
            f.fmt.pix_mp = p;
        }
        xioctl(fd, S_FMT, &mut f).map_err(|e| err("S_FMT (frames, after a stream change)", e))?;
        let p = unsafe { f.fmt.pix_mp };
        if p.pixelformat != self.layout.fourcc {
            return Err("decoder changed its frame format mid-clip".into());
        }
        self.layout.coded_height = p.height;
        self.layout.bytesperline = p.plane_fmt[0].bytesperline;
        self.layout.dmabufs = alloc_capture(fd, capture_count(fd))?;
        self.changed = false;
        self.start_capture()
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
                    if b.flags & BUF_FLAG_LAST != 0 && plane.bytesused == 0 {
                        // End of the old buffer set: the decoder wants new buffers.
                        self.changed = true;
                        return Ok(None);
                    }
                    if b.flags & BUF_FLAG_ERROR != 0 || plane.bytesused == 0 {
                        self.queue_frame(b.index)?;
                        continue;
                    }
                    let ts_us = b.timestamp.sec * 1_000_000 + b.timestamp.usec;
                    return Ok(Some(Frame { index: b.index, ts_us }));
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => return Ok(None),
                Err(e) if e.raw_os_error() == Some(EPIPE) => {
                    self.changed = true;
                    return Ok(None);
                }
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

/// The decoder's minimum plus spares: one on screen, one being drawn, a couple decoded ahead.
fn capture_count(fd: RawFd) -> u32 {
    let mut ctrl = Control { id: CID_MIN_BUFFERS_FOR_CAPTURE, value: 0 };
    let min = if xioctl(fd, G_CTRL, &mut ctrl).is_ok() { ctrl.value.max(1) as u32 } else { 4 };
    (min + 4).min(MAX_CAPTURE)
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
