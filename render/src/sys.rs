//! poll(2), shared by the display, playback and daemon loops.

use std::ffi::{c_int, c_ulong};
use std::os::fd::RawFd;

#[repr(C)]
pub struct PollFd {
    pub fd: c_int,
    pub events: i16,
    pub revents: i16,
}

pub const POLLIN: i16 = 1;
pub const POLLOUT: i16 = 4;

extern "C" {
    #[link_name = "poll"]
    fn c_poll(fds: *mut PollFd, nfds: c_ulong, timeout: c_int) -> c_int;
}

pub fn pollfd(fd: RawFd, events: i16) -> PollFd {
    PollFd { fd, events, revents: 0 }
}

/// Waits up to `timeout_ms` for any of `fds`; returns poll's result (-1 on error, 0 on timeout).
pub fn poll(fds: &mut [PollFd], timeout_ms: i32) -> i32 {
    unsafe { c_poll(fds.as_mut_ptr(), fds.len() as c_ulong, timeout_ms) }
}
