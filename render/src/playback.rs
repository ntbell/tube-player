//! One clip being played by the daemon: feeds the decoder, paces frames to their timestamps,
//! loops a set number of times (or forever), and reports when the last loop has finished.
//! Never sleeps: `step` does whatever is due and says how long until the next thing is.

use std::collections::VecDeque;
use std::os::fd::RawFd;
use std::time::{Duration, Instant};

use crate::effects::Effects;
use crate::egl::Display;
use crate::mp4::Reader;
use crate::v4l2::{Decoder, Frame};
use crate::video::VideoTextures;

pub enum Step {
    /// Nothing more to do for this long (unless the decoder or a client wakes us).
    Wait(Duration),
    /// The last loop has been shown.
    Ended,
}

pub struct Playback {
    // Field order matters: textures (which reference the decoder's buffers) drop before the decoder.
    vt: VideoTextures,
    dec: Decoder,
    reader: Reader,
    pub path: String,
    pub width: u32,
    pub height: u32,
    n: usize,
    timescale: i64,
    clip_us: i64,
    frame_us: i64,
    next: usize,
    loop_base_us: i64,
    /// Extra passes still to start after the current one; None = forever.
    loops_left: Option<u64>,
    input_done: bool,
    end_pts_us: i64,
    pending: VecDeque<Frame>,
    on_screen: Option<u32>,
    clock: Option<(Instant, i64)>,
    pub shown: u64,
    pub dropped: u64,
    recent: VecDeque<Instant>,
}

impl Playback {
    pub fn open(d: &Display, path: &str, cap_fourcc: u32, loops: Option<u64>) -> Result<Playback, String> {
        let reader = Reader::open(path)?;
        let (w, h) = (reader.track.width, reader.track.height);
        let n = reader.track.samples.len();
        if n == 0 {
            return Err("the clip lists no frames in its index; it is probably a fragmented (streaming) MP4. \
                        Convert it to a regular MP4 first"
                .into());
        }
        let timescale = reader.track.timescale as i64;
        let clip_us = reader.track.duration * 1_000_000 / timescale;
        let dec = Decoder::open("/dev/video10", w, h, cap_fourcc)?;
        let vt = VideoTextures::new(d, &dec.layout, w, h)?;
        Ok(Playback {
            vt,
            dec,
            reader,
            path: path.to_string(),
            width: w,
            height: h,
            n,
            timescale,
            clip_us,
            frame_us: (clip_us / n as i64).max(1),
            next: 0,
            loop_base_us: 0,
            loops_left: loops,
            input_done: false,
            end_pts_us: 0,
            pending: VecDeque::new(),
            on_screen: None,
            clock: None,
            shown: 0,
            dropped: 0,
            recent: VecDeque::new(),
        })
    }

    pub fn first_texture(&self) -> u32 {
        self.vt.texture(0)
    }

    pub fn fd(&self) -> RawFd {
        self.dec.fd()
    }

    /// Whether the decoder can take more input (decides whether to wait for POLLOUT).
    pub fn wants_input(&self) -> bool {
        !self.input_done
    }

    /// Frames shown in the last second.
    pub fn fps(&self) -> usize {
        self.recent.len()
    }

    /// `loops` = extra passes after the current one (mpv's loop-file); None = forever.
    pub fn set_loops(&mut self, loops: Option<u64>) {
        self.loops_left = loops;
        if self.input_done && loops != Some(0) {
            // The last pass was already fed: start feeding another one.
            self.input_done = false;
            self.next = 0;
            self.loop_base_us += self.clip_us;
            self.loops_left = loops.map(|l| l - 1);
        }
    }

    fn feed(&mut self) -> Result<(), String> {
        while !self.input_done {
            let Some(i) = self.dec.free_input()? else { break };
            let first = self.next == 0;
            let len = self.reader.read_annexb(self.next, first, self.dec.input_buf(i))?;
            let pts = self.loop_base_us + self.reader.track.samples[self.next].pts * 1_000_000 / self.timescale;
            self.dec.queue_input(i, len, pts)?;
            self.next += 1;
            if self.next == self.n {
                match self.loops_left {
                    Some(0) => {
                        self.input_done = true;
                        self.end_pts_us = self.loop_base_us + self.clip_us;
                    }
                    l => {
                        self.loops_left = l.map(|v| v - 1);
                        self.next = 0;
                        self.loop_base_us += self.clip_us;
                    }
                }
            }
        }
        Ok(())
    }

    pub fn step(&mut self, d: &mut Display, fx: &mut Effects, effect: usize) -> Result<Step, String> {
        self.feed()?;
        while let Some(f) = self.dec.next_frame()? {
            self.pending.push_back(f);
        }
        while let Some(&f) = self.pending.front() {
            let now = Instant::now();
            let (t0, p0) = *self.clock.get_or_insert((now, f.ts_us));
            let due = t0 + Duration::from_micros((f.ts_us - p0).max(0) as u64);
            if now + Duration::from_millis(3) < due {
                return Ok(Step::Wait(due - now - Duration::from_millis(3)));
            }
            self.pending.pop_front();
            if now > due + Duration::from_micros(self.frame_us as u64) {
                self.dropped += 1;
                self.dec.queue_frame(f.index)?;
                continue;
            }
            fx.draw(effect, self.vt.texture(f.index));
            d.present()?;
            let shown_at = Instant::now();
            if self.shown == 0 {
                // The first present may include the mode-set; start the clock once it's on screen.
                self.clock = Some((shown_at, f.ts_us));
            }
            self.shown += 1;
            self.recent.push_back(shown_at);
            while self.recent.front().is_some_and(|t| shown_at - *t > Duration::from_secs(1)) {
                self.recent.pop_front();
            }
            if let Some(old) = self.on_screen.replace(f.index) {
                self.dec.queue_frame(old)?;
            }
            self.feed()?;
        }
        if self.input_done {
            if let Some((t0, p0)) = self.clock {
                let end = t0 + Duration::from_micros((self.end_pts_us - p0).max(0) as u64);
                if Instant::now() > end + Duration::from_millis(150) {
                    return Ok(Step::Ended);
                }
            }
        }
        Ok(Step::Wait(Duration::from_millis(20)))
    }
}
