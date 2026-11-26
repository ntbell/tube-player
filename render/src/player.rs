//! Playback loop: feeds the decoder, paces decoded frames to their timestamps, draws them through
//! the current effect, presents them on vblank, and loops the clip seamlessly by restarting the
//! bitstream without flushing the decoder.

use std::collections::VecDeque;
use std::ffi::{c_int, c_ulong};
use std::path::Path;
use std::time::{Duration, Instant};

use crate::effects::Effects;
use crate::egl::Display;
use crate::mp4::Reader;
use crate::v4l2::{Decoder, Frame};
use crate::video::VideoTextures;

#[repr(C)]
struct PollFd {
    fd: c_int,
    events: i16,
    revents: i16,
}
const POLLIN: i16 = 1;
const POLLPRI: i16 = 2;
const POLLOUT: i16 = 4;
extern "C" {
    fn poll(fds: *mut PollFd, nfds: c_ulong, timeout: c_int) -> c_int;
}

/// Effects in the panel's order (tube/effects.py CATALOG): grouped, None first.
pub const ORDER: &[&str] = &[
    "none", "crt", "scanlines", "vhs", "cctv", "signalloss", "grain", "vintage", "gameboy", "cga",
    "teletext", "ascii", "ledmatrix", "lcd", "pixelate", "posterize", "glitch", "datamosh", "trails",
    "motionheat", "chromatic", "thermal", "nightvision", "infrared", "neon", "oscilloscope", "hologram",
    "halftone", "duotone", "bw", "sepia", "colorshift", "invert", "contrast", "vivid", "bright",
    "vignette", "kaleidoscope", "psychedelic", "swirl", "ripple", "fisheye", "mirror", "flip",
    "rotate180",
];

#[derive(Default)]
pub struct Stats {
    pub shown: u64,
    pub dropped: u64,
    pub decoded: u64,
    pub loops: u64,
    pub late_max_ms: f32,
}

pub struct Options {
    pub cap_fourcc: u32,
    pub retarget_each_frame: bool,
    pub seconds: f32,
    pub report_every: f32,
    pub shaders: String,
    pub effect: String,
    /// Benchmark: show every effect for this many seconds and time each one.
    pub bench_each: Option<f32>,
}

#[derive(Default, Clone)]
struct BenchRow {
    frames: u32,
    gpu_sum_ms: f32,
    gpu_max_ms: f32,
    dropped: u32,
    cpu_ticks: u64,
    secs: f32,
}

pub fn play(d: &mut Display, path: &str, opt: &Options) -> Result<Stats, String> {
    let mut reader = Reader::open(path)?;
    let (w, h) = (reader.track.width, reader.track.height);
    let ts = reader.track.timescale as i64;
    let to_us = |t: i64| t * 1_000_000 / ts;
    let n = reader.track.samples.len();
    if n == 0 {
        return Err("the clip lists no frames in its index; it is probably a fragmented (streaming) MP4. \
                    Convert it to a regular MP4 first"
            .into());
    }
    let clip_us = to_us(reader.track.duration);
    let frame_us = (clip_us / n as i64).max(1);
    println!(
        "clip: {w}x{h}, {n} frames, {:.2} s, {:.2} fps",
        clip_us as f32 / 1e6,
        n as f32 / (clip_us as f32 / 1e6)
    );

    let mut dec = Decoder::open("/dev/video10", w, h, opt.cap_fourcc)?;
    let mut vt = VideoTextures::new(d, &dec.layout, w, h)?;
    vt.retarget_each_frame = opt.retarget_each_frame;
    let t_fx = Instant::now();
    let mut fx = Effects::load(Path::new(&opt.shaders), d.width, d.height, ORDER)?;
    println!("compiled {} effects in {} ms", fx.list.len(), t_fx.elapsed().as_millis());
    let t_warm = Instant::now();
    fx.warm_up(vt.texture(0));
    println!("warmed up all effects in {} ms", t_warm.elapsed().as_millis());
    let mut effect = fx.index(&opt.effect).ok_or_else(|| format!("no effect called {:?}", opt.effect))?;
    let bench = opt.bench_each;
    if bench.is_some() {
        effect = 0;
    }
    let mut rows = vec![BenchRow::default(); fx.list.len()];
    let mut effect_since = Instant::now();
    let mut effect_cpu0 = crate::cpu_ticks();
    if bench.is_some() {
        println!("-> {}", fx.list[effect].id);
    }

    let mut st = Stats::default();
    let mut next = 0usize; // next sample to feed
    let mut loop_base_us = 0i64;
    let mut pending: VecDeque<Frame> = VecDeque::new();
    let mut on_screen: Option<u32> = None;
    let mut clock: Option<(Instant, i64)> = None;

    let start = Instant::now();
    let mut report_at = opt.report_every;
    let mut cpu_mark = (crate::cpu_ticks(), Instant::now(), 0u64, 0u64);

    loop {
        if let Some(each) = bench {
            if effect_since.elapsed().as_secs_f32() >= each {
                let r = &mut rows[effect];
                r.cpu_ticks = crate::cpu_ticks() - effect_cpu0;
                r.secs = effect_since.elapsed().as_secs_f32();
                effect += 1;
                if effect == fx.list.len() {
                    break;
                }
                println!("-> {}", fx.list[effect].id);
                effect_since = Instant::now();
                effect_cpu0 = crate::cpu_ticks();
            }
        } else if start.elapsed().as_secs_f32() >= opt.seconds {
            break;
        }

        // 1. Keep the decoder's input full.
        while let Some(i) = dec.free_input()? {
            let first = next == 0;
            let buf = dec.input_buf(i);
            let len = reader.read_annexb(next, first, buf)?;
            let pts = loop_base_us + to_us(reader.track.samples[next].pts);
            dec.queue_input(i, len, pts)?;
            next += 1;
            if next == n {
                next = 0;
                loop_base_us += clip_us;
                st.loops += 1;
            }
        }
        // 2. Collect decoded frames.
        while let Some(f) = dec.next_frame()? {
            st.decoded += 1;
            pending.push_back(f);
        }
        // 3. Show the next frame when it is due.
        if let Some(f) = pending.pop_front() {
            let now = Instant::now();
            let (t0, pts0) = *clock.get_or_insert((now, f.ts_us));
            let due = t0 + Duration::from_micros((f.ts_us - pts0).max(0) as u64);
            if now > due + Duration::from_micros(frame_us as u64) {
                // More than a frame late: skip it so playback catches up.
                st.dropped += 1;
                rows[effect].dropped += 1;
                st.late_max_ms = st.late_max_ms.max((now - due).as_secs_f32() * 1000.0);
                dec.queue_frame(f.index)?;
                continue;
            }
            if due > now + Duration::from_millis(3) {
                std::thread::sleep(due - now - Duration::from_millis(3));
            }
            let tex = vt.texture(f.index);
            if bench.is_some() {
                let t = Instant::now();
                fx.draw(effect, tex);
                fx.finish();
                let ms = t.elapsed().as_secs_f32() * 1000.0;
                let r = &mut rows[effect];
                r.frames += 1;
                r.gpu_sum_ms += ms;
                r.gpu_max_ms = r.gpu_max_ms.max(ms);
            } else {
                fx.draw(effect, tex);
            }
            d.present()?;
            if st.shown == 0 {
                // The first present includes the mode-set (~150 ms); start the clock once it's on screen.
                clock = Some((Instant::now(), f.ts_us));
            }
            st.shown += 1;
            if let Some(old) = on_screen.replace(f.index) {
                dec.queue_frame(old)?;
            }
        } else {
            // Nothing decoded yet: wait for the decoder.
            let mut p = PollFd { fd: dec.fd(), events: POLLIN | POLLOUT | POLLPRI, revents: 0 };
            unsafe { poll(&mut p, 1, 20) };
            if p.revents & POLLPRI != 0 && dec.take_events() {
                println!("  (decoder reported a source change)");
            }
        }

        let el = start.elapsed().as_secs_f32();
        if bench.is_none() && el >= report_at {
            let (t0, i0, s0, d0) = cpu_mark;
            let secs = i0.elapsed().as_secs_f32();
            let cpu = (crate::cpu_ticks() - t0) as f32 / 100.0 / secs * 100.0;
            println!(
                "  {el:5.1}s  shown {:.1} fps  dropped {}  loops {}  CPU {cpu:.1}%",
                (st.shown - s0) as f32 / secs,
                st.dropped - d0,
                st.loops
            );
            cpu_mark = (crate::cpu_ticks(), Instant::now(), st.shown, st.dropped);
            report_at += opt.report_every;
        }
    }

    if bench.is_some() {
        println!("\n{:<14} {:>7} {:>7} {:>6} {:>8} {:>6}", "effect", "gpu avg", "gpu max", "fps", "dropped", "CPU");
        for (i, r) in rows.iter().enumerate() {
            let avg = if r.frames > 0 { r.gpu_sum_ms / r.frames as f32 } else { 0.0 };
            let secs = r.secs.max(0.001);
            println!(
                "{:<14} {:>5.1}ms {:>5.1}ms {:>6.1} {:>8} {:>5.1}%",
                fx.list[i].id,
                avg,
                r.gpu_max_ms,
                r.frames as f32 / secs,
                r.dropped,
                r.cpu_ticks as f32 / 100.0 / secs * 100.0
            );
        }
    }
    vt.clear_black();
    d.present()?;
    Ok(st)
}
