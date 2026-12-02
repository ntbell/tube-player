#[macro_use]
mod dl;
mod daemon;
mod effects;
mod egl;
mod gl;
mod kms;
mod mp4;
mod playback;
mod player;
mod screen;
mod sys;
mod v4l2;
mod video;

use std::time::Instant;

use kms::ModeWant;

const USAGE: &str = "usage: tube-render [--card /dev/dri/card0] [--mode WxH[@HZ]] [--shaders DIR] \
(--daemon --socket PATH | --list-modes | --test-colors SECONDS | \
--play FILE [--seconds N] [--format nv12|yu12|rgba] [--retarget] [--effect ID] [--bench SECONDS_EACH])";

fn main() {
    if let Err(e) = run() {
        eprintln!("tube-render: {e}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), String> {
    let mut card = "/dev/dri/card0".to_string();
    let mut want = None;
    let mut test_secs = None;
    let mut list = false;
    let mut play = None;
    let mut daemon_mode = false;
    let mut socket = "/run/tube/render.sock".to_string();
    let mut opt = player::Options {
        // RGBA: the decoder converts YUV once in its own hardware. With NV12 the GPU redoes the YUV
        // maths on every texture read, so multi-tap effects cost up to 25% more (neon 16.0 -> 12.0 ms).
        cap_fourcc: v4l2::FMT_RGBA,
        retarget_each_frame: false,
        seconds: 30.0,
        report_every: 5.0,
        shaders: "/opt/tube/render/shaders".into(),
        effect: "none".into(),
        bench_each: None,
    };
    let mut args = std::env::args().skip(1);
    while let Some(a) = args.next() {
        let mut val = || args.next().ok_or_else(|| USAGE.to_string());
        match a.as_str() {
            "--card" => card = val()?,
            "--mode" => {
                let m = val()?;
                want = Some(ModeWant::parse(&m).ok_or_else(|| format!("bad --mode {m:?}, expected e.g. 800x600@60"))?);
            }
            "--list-modes" => list = true,
            "--test-colors" => test_secs = Some(val()?.parse::<f32>().map_err(|_| USAGE.to_string())?),
            "--play" => play = Some(val()?),
            "--seconds" => opt.seconds = val()?.parse().map_err(|_| USAGE.to_string())?,
            "--format" => {
                opt.cap_fourcc = match val()?.as_str() {
                    "nv12" => v4l2::FMT_NV12,
                    "yu12" => v4l2::FMT_YU12,
                    "rgba" => v4l2::FMT_RGBA,
                    other => return Err(format!("unknown --format {other:?}")),
                }
            }
            "--retarget" => opt.retarget_each_frame = true,
            "--shaders" => opt.shaders = val()?,
            "--effect" => opt.effect = val()?,
            "--bench" => opt.bench_each = Some(val()?.parse().map_err(|_| USAGE.to_string())?),
            "--daemon" => daemon_mode = true,
            "--socket" => socket = val()?,
            _ => return Err(USAGE.into()),
        }
    }
    if !daemon_mode && !list && test_secs.is_none() && play.is_none() {
        return Err(USAGE.into());
    }

    let mut d = egl::Display::open(&card, want)?;
    if daemon_mode {
        let o = daemon::DaemonOptions { socket, shaders: opt.shaders.clone(), cap_fourcc: opt.cap_fourcc };
        return daemon::run(&mut d, &o);
    }
    println!("screen: {} ({} modes offered)", d.kms.mode.label(), d.kms.modes.len());
    if list {
        for m in &d.kms.modes {
            println!("  {}{}", m.label(), if m.preferred() { "  (preferred)" } else { "" });
        }
        return Ok(());
    }
    if let Some(path) = play {
        let st = player::play(&mut d, &path, &opt)?;
        println!(
            "done: shown {}, dropped {} (worst {:.1} ms late), decoded {}, loops {}",
            st.shown, st.dropped, st.late_max_ms, st.decoded, st.loops
        );
        return Ok(());
    }

    let gl = gl::Gl::load()?;
    println!("GL: {} / {}", gl.string(gl::RENDERER), gl.string(gl::VERSION));
    let secs = test_secs.unwrap();
    let colors = [(1.0, 0.0, 0.0, "red"), (0.0, 1.0, 0.0, "green"), (0.0, 0.0, 1.0, "blue"), (1.0, 1.0, 1.0, "white")];
    unsafe { (gl.glViewport)(0, 0, d.width as i32, d.height as i32) };
    let start = Instant::now();
    let cpu0 = cpu_ticks();
    let mut frames = 0u32;
    let mut shown = usize::MAX;
    while start.elapsed().as_secs_f32() < secs {
        let i = (start.elapsed().as_secs() as usize / 2) % colors.len();
        if i != shown {
            println!("  showing {}", colors[i].3);
            shown = i;
        }
        let (r, g, b, _) = colors[i];
        unsafe {
            (gl.glClearColor)(r, g, b, 1.0);
            (gl.glClear)(gl::COLOR_BUFFER_BIT);
        }
        d.present()?;
        frames += 1;
    }
    let el = start.elapsed().as_secs_f32();
    let cpu = (cpu_ticks() - cpu0) as f32 / 100.0 / el * 100.0;
    println!("{frames} frames in {el:.1} s = {:.1} fps, CPU {cpu:.1}%", frames as f32 / el);
    Ok(())
}

/// utime + stime of this process in clock ticks (100 per second on the Pi).
pub fn cpu_ticks() -> u64 {
    let s = std::fs::read_to_string("/proc/self/stat").unwrap_or_default();
    let rest = s.rsplit_once(')').map(|(_, r)| r).unwrap_or("");
    let f: Vec<&str> = rest.split_whitespace().collect();
    f.get(11).and_then(|v| v.parse::<u64>().ok()).unwrap_or(0) + f.get(12).and_then(|v| v.parse::<u64>().ok()).unwrap_or(0)
}
