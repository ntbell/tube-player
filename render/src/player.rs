//! `--play`: plays one clip from the command line for testing, or with `--bench` shows every
//! effect in turn and times each one on the GPU. Built on the same Playback the daemon uses.

use std::path::Path;
use std::time::Instant;

use crate::effects::Effects;
use crate::egl::Display;
use crate::playback::{Playback, Step};
use crate::screen::Screen;

/// Effects in the panel's order (tube/effects.py CATALOG): grouped, None first.
pub const ORDER: &[&str] = &[
    "none", "crt", "scanlines", "vhs", "cctv", "signalloss", "grain", "vintage", "vroll", "ghosting",
    "rfnoise", "weaksignal", "composite", "interlace", "afterglow", "breathing", "gameboy", "cga",
    "teletext", "ascii", "ledmatrix", "lcd", "pixelate", "posterize", "glitch", "datamosh", "trails",
    "motionheat", "chromatic", "thermal", "nightvision", "infrared", "neon", "oscilloscope", "hologram",
    "halftone", "duotone", "bw", "sepia", "colorshift", "invert", "contrast", "vivid", "bright",
    "vignette", "kaleidoscope", "psychedelic", "swirl", "ripple", "fisheye", "mirror", "flip",
    "rotate180",
];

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
    dropped: u64,
    cpu_ticks: u64,
    secs: f32,
}

pub fn play(d: &mut Display, path: &str, opt: &Options) -> Result<Playback, String> {
    let mut pb = Playback::open(d, path, opt.cap_fourcc, None)?;
    pb.set_retarget(opt.retarget_each_frame);
    println!("{}", pb.info());
    let t = Instant::now();
    let mut fx = Effects::load(Path::new(&opt.shaders), d.width, d.height, ORDER)?;
    println!("compiled {} effects in {} ms", fx.list.len(), t.elapsed().as_millis());
    let t = Instant::now();
    fx.warm_up(pb.first_texture());
    println!("warmed up all effects in {} ms", t.elapsed().as_millis());
    let mut scr = Screen::new(d.width, d.height)?;
    scr.animate_power = false;

    let bench = opt.bench_each;
    pb.measure_gpu = bench.is_some();
    let mut effect = match bench {
        Some(_) => 0,
        None => fx.index(&opt.effect).ok_or_else(|| format!("no effect called {:?}", opt.effect))?,
    };
    let mut rows = vec![BenchRow::default(); fx.list.len()];
    // (start time, CPU ticks, frames shown, frames dropped) for the current effect / report period.
    let mark = |pb: &Playback| (Instant::now(), crate::cpu_ticks(), pb.shown, pb.dropped);
    let mut since = mark(&pb);
    let start = Instant::now();
    let mut report_at = opt.report_every;
    if bench.is_some() {
        println!("-> {}", fx.list[effect].id);
    }

    loop {
        match bench {
            Some(each) if since.0.elapsed().as_secs_f32() >= each => {
                let r = &mut rows[effect];
                r.cpu_ticks = crate::cpu_ticks() - since.1;
                r.secs = since.0.elapsed().as_secs_f32();
                r.dropped = pb.dropped - since.3;
                effect += 1;
                if effect == fx.list.len() {
                    break;
                }
                println!("-> {}", fx.list[effect].id);
                since = mark(&pb);
            }
            None if start.elapsed().as_secs_f32() >= opt.seconds => break,
            _ => {}
        }
        if let Step::Wait(w) = pb.step(d, &mut scr, &mut fx, effect)? {
            pb.wait(w);
        }
        for ms in pb.gpu_ms.drain(..) {
            let r = &mut rows[effect];
            r.frames += 1;
            r.gpu_sum_ms += ms;
            r.gpu_max_ms = r.gpu_max_ms.max(ms);
        }
        let el = start.elapsed().as_secs_f32();
        if bench.is_none() && el >= report_at {
            let secs = since.0.elapsed().as_secs_f32();
            let cpu = (crate::cpu_ticks() - since.1) as f32 / 100.0 / secs * 100.0;
            println!(
                "  {el:5.1}s  shown {:.1} fps  dropped {}  loops {}  CPU {cpu:.1}%",
                (pb.shown - since.2) as f32 / secs,
                pb.dropped - since.3,
                pb.loops
            );
            since = mark(&pb);
            report_at += opt.report_every;
        }
    }

    if bench.is_some() {
        println!("\n{:<14} {:>7} {:>7} {:>6} {:>8} {:>6}", "effect", "gpu avg", "gpu max", "fps", "dropped", "CPU");
        for (e, r) in fx.list.iter().zip(&rows) {
            let secs = r.secs.max(0.001);
            println!(
                "{:<14} {:>5.1}ms {:>5.1}ms {:>6.1} {:>8} {:>5.1}%",
                e.id,
                if r.frames > 0 { r.gpu_sum_ms / r.frames as f32 } else { 0.0 },
                r.gpu_max_ms,
                r.frames as f32 / secs,
                r.dropped,
                r.cpu_ticks as f32 / 100.0 / secs * 100.0
            );
        }
    }
    fx.clear_black();
    d.present()?;
    Ok(pb)
}
