//! Daemon mode: tube's Python app drives the renderer over a Unix socket, one JSON object per line:
//!   {"command": ["loadfile", path, "replace"], "request_id": 1}
//!   {"command": ["stop"]}
//!   {"command": ["set_property", "loop-file", "inf" | "no" | N]}
//!   {"command": ["set_property", "effect", "<effect id>"]}           an effect from the shader folder
//!   {"command": ["get_property", name]}
//! Old-TV touches (see screen.rs):
//!   {"command": ["set_property", "power", true | false]}           screen signal on / off (animated)
//!   {"command": ["set_property", "power-animation", true | false]}
//!   {"command": ["set_property", "static", ms]}                    static over the picture for ms
//!   {"command": ["set_property", "label", {"text": "Curved CRT", "secs": 3}]}   green label, top right
//!   {"command": ["set_property", "clock", {"text": "8:05 PM", "secs": 10}]}   VCR clock, bottom left
//!   {"command": ["set_property", "screen-fit", {"zoom", "stretch", "x", "y", "corner"}]}
//! Replies: {"request_id": 1, "error": "success", "data": ...}. Events go to every client:
//!   {"event": "video-start"}                                       the new clip's first frame is up
//!   {"event": "end-file", "reason": "eof" | "error"}

use std::io::{ErrorKind, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::time::{Duration, Instant};

/// Static and other overlays with nothing else drawing redraw at about 30 fps.
const OVERLAY_FRAME: Duration = Duration::from_millis(33);

use serde_json::{json, Value};

use crate::effects::Effects;
use crate::egl::Display;
use crate::playback::{Playback, Step};
use crate::player::ORDER;
use crate::screen::{Fit, Screen};
use crate::sys::{self, pollfd, POLLIN, POLLOUT};

pub struct DaemonOptions {
    pub socket: String,
    pub shaders: String,
    pub cap_fourcc: u32,
}

struct Client {
    s: UnixStream,
    buf: Vec<u8>,
    dead: bool,
}

impl Client {
    fn send(&mut self, v: &Value) {
        let mut line = v.to_string();
        line.push('\n');
        // Replies are tiny; a client that can't take 4 KB of them is gone.
        if self.s.write_all(line.as_bytes()).is_err() {
            self.dead = true;
        }
    }
}

struct State {
    /// A loadfile is answered at once and the clip opened right after the replies go out,
    /// so a slow open (first-time effect warm-up, a busy Pi) never times out the caller.
    load: Option<String>,
    effect: usize,
    loops: Option<u64>,
    playback: Option<Playback>,
    warmed: bool,
    dropped_before: u64,
    /// The current clip's first frame is up ("video-start" sent).
    started: bool,
    last_present: Instant,
    /// For the log line once the clip is up: path, when its open began, open time in ms.
    load_info: Option<(String, Instant, u128)>,
}

pub fn run(d: &mut Display, o: &DaemonOptions) -> Result<(), String> {
    let mut fx = Effects::load(Path::new(&o.shaders), d.width, d.height, ORDER)?;
    let mut scr = Screen::new(d.width, d.height)?;
    let _ = std::fs::remove_file(&o.socket);
    let listener = UnixListener::bind(&o.socket).map_err(|e| format!("can't listen on {}: {e}", o.socket))?;
    listener.set_nonblocking(true).map_err(|e| e.to_string())?;
    black(d, &mut fx)?;
    eprintln!("tube-render: {} effects ready, screen {}, listening on {}", fx.list.len(), d.kms.mode.label(), o.socket);

    let mut st = State {
        load: None,
        effect: fx.index("none").unwrap_or(0),
        loops: None,
        playback: None,
        warmed: false,
        dropped_before: 0,
        started: false,
        last_present: Instant::now(),
        load_info: None,
    };
    let mut clients: Vec<Client> = Vec::new();

    loop {
        let mut events: Vec<Value> = Vec::new();

        // New clients.
        loop {
            match listener.accept() {
                Ok((s, _)) => {
                    if s.set_nonblocking(true).is_ok() {
                        let _ = s.set_write_timeout(Some(Duration::from_millis(200)));
                        clients.push(Client { s, buf: Vec::new(), dead: false });
                    }
                }
                Err(e) if e.kind() == ErrorKind::WouldBlock => break,
                Err(e) => {
                    eprintln!("tube-render: accept failed: {e}");
                    break;
                }
            }
        }

        // Commands.
        for c in clients.iter_mut() {
            let mut chunk = [0u8; 4096];
            loop {
                match c.s.read(&mut chunk) {
                    Ok(0) => {
                        c.dead = true;
                        break;
                    }
                    Ok(n) => c.buf.extend_from_slice(&chunk[..n]),
                    Err(e) if e.kind() == ErrorKind::WouldBlock => break,
                    Err(_) => {
                        c.dead = true;
                        break;
                    }
                }
            }
            while let Some(pos) = c.buf.iter().position(|&b| b == b'\n') {
                let line: Vec<u8> = c.buf.drain(..=pos).collect();
                let Ok(msg) = serde_json::from_slice::<Value>(&line) else { continue };
                let rid = msg.get("request_id").cloned().unwrap_or(json!(0));
                let reply = match handle(&msg["command"], &mut st, d, &mut scr, &mut fx) {
                    Ok(data) => json!({"request_id": rid, "error": "success", "data": data}),
                    Err(e) => json!({"request_id": rid, "error": e}),
                };
                c.send(&reply);
            }
        }

        // A clip requested above (already answered).
        if let Some(path) = st.load.take() {
            st.started = false;
            if scr.static_showing() {
                // Channel change: static goes up now, before the (blocking) open, and stays up
                // until the new clip's first frame is ready.
                scr.hold_static(true);
                scr.frame(&mut fx, st.effect, None);
                d.present()?;
                st.last_present = Instant::now();
            }
            let t = Instant::now();
            match Playback::open(d, &path, o.cap_fourcc, st.loops) {
                Ok(pb) => {
                    let opened = t.elapsed();
                    if !st.warmed {
                        fx.warm_up(pb.first_texture());
                        st.warmed = true;
                    }
                    st.load_info = Some((path, t, opened.as_millis()));
                    st.playback = Some(pb);
                }
                Err(e) => {
                    eprintln!("tube-render: can't play {path}: {e}");
                    scr.hold_static(false);
                    black(d, &mut fx)?;
                    events.push(json!({"event": "end-file", "reason": "error", "file_error": e}));
                }
            }
        }

        // Playback.
        let mut wait = Duration::from_millis(1000);
        if let Some(pb) = st.playback.as_mut() {
            let shown_before = pb.shown;
            let r = pb.step(d, &mut scr, &mut fx, st.effect);
            if pb.shown != shown_before {
                st.last_present = Instant::now();
                if !st.started {
                    st.started = true;
                    scr.hold_static(false);
                    events.push(json!({"event": "video-start"}));
                    if let Some((path, t, opened)) = st.load_info.take() {
                        eprintln!(
                            "tube-render: playing {path} (opened in {opened} ms, first frame in {} ms)",
                            t.elapsed().as_millis()
                        );
                    }
                }
            }
            match r {
                Ok(Step::Wait(w)) => wait = w,
                Ok(Step::Ended) => {
                    st.dropped_before += pb.dropped;
                    st.playback = None; // the last frame stays on screen until the next clip
                    events.push(json!({"event": "end-file", "reason": "eof"}));
                    wait = Duration::ZERO;
                }
                Err(e) => {
                    eprintln!("tube-render: playback failed: {e}");
                    st.dropped_before += pb.dropped;
                    st.playback = None;
                    scr.hold_static(false);
                    black(d, &mut fx)?;
                    events.push(json!({"event": "end-file", "reason": "error"}));
                    wait = Duration::ZERO;
                }
            }
        }
        if scr.off_done() {
            screen_off(&mut st, d, &mut scr, &mut fx)?;
        } else if scr.busy()
            && (st.playback.is_none() || (scr.static_showing() && st.last_present.elapsed() >= OVERLAY_FRAME))
        {
            // Static, a label or the power-off animation with no video under it, or static while
            // the next clip is still opening/decoding: redraw at 30 fps.
            scr.frame(&mut fx, st.effect, None);
            d.present()?;
            st.last_present = Instant::now();
            wait = wait.min(OVERLAY_FRAME);
        }
        if scr.static_showing() {
            wait = wait.min(OVERLAY_FRAME.saturating_sub(st.last_present.elapsed()));
        }

        for ev in &events {
            for c in clients.iter_mut() {
                c.send(ev);
            }
        }
        clients.retain(|c| !c.dead);

        // Sleep until something is due or someone talks to us.
        let mut fds = vec![pollfd(listener.as_raw_fd(), POLLIN)];
        fds.extend(clients.iter().map(|c| pollfd(c.s.as_raw_fd(), POLLIN)));
        if let Some(pb) = &st.playback {
            let ev = if pb.wants_input() { POLLIN | POLLOUT } else { POLLIN };
            fds.push(pollfd(pb.fd(), ev));
        }
        let ms = wait.as_micros().div_ceil(1000).min(1000) as i32;
        if ms > 0 {
            sys::poll(&mut fds, ms);
        }
    }
}

fn black(d: &mut Display, fx: &mut Effects) -> Result<(), String> {
    fx.clear_black();
    d.present()
}

/// Ends playback and switches the video signal off.
fn screen_off(st: &mut State, d: &mut Display, scr: &mut Screen, fx: &mut Effects) -> Result<(), String> {
    scr.finish_off();
    st.load = None;
    if let Some(old) = st.playback.take() {
        st.dropped_before += old.dropped;
    }
    black(d, fx)?;
    d.kms.set_power(false)
}

fn screen_on(d: &mut Display, scr: &mut Screen, fx: &mut Effects) -> Result<(), String> {
    if d.kms.is_on() && !scr.turning_off() {
        return Ok(());
    }
    scr.finish_off();
    d.kms.set_power(true)?;
    scr.start_on();
    black(d, fx) // sets the mode now, so the screen has the signal back before the first clip
}

fn num(v: &Value, key: &str, default: f32, lo: f32, hi: f32) -> f32 {
    v.get(key).and_then(Value::as_f64).map_or(default, |x| (x as f32).clamp(lo, hi))
}

fn parse_loops(v: &Value) -> Result<Option<u64>, String> {
    match v {
        Value::String(s) if s == "inf" || s == "yes" => Ok(None),
        Value::String(s) if s == "no" => Ok(Some(0)),
        Value::String(s) => s.parse().map(Some).map_err(|_| "invalid value".into()),
        Value::Bool(b) => Ok(if *b { None } else { Some(0) }),
        Value::Number(n) => n.as_u64().map(Some).ok_or_else(|| "invalid value".into()),
        _ => Err("invalid value".into()),
    }
}

fn handle(
    cmd: &Value,
    st: &mut State,
    d: &mut Display,
    scr: &mut Screen,
    fx: &mut Effects,
) -> Result<Value, String> {
    let args = cmd.as_array().ok_or("invalid parameter")?;
    let name = args.first().and_then(Value::as_str).ok_or("invalid parameter")?;
    let arg = |i: usize| args.get(i).ok_or_else(|| "invalid parameter".to_string());
    match name {
        "loadfile" => {
            let path = arg(1)?.as_str().ok_or("invalid parameter")?;
            screen_on(d, scr, fx)?; // a clip always means the screen is wanted
            if let Some(old) = st.playback.take() {
                st.dropped_before += old.dropped;
            }
            st.load = Some(path.to_string());
            Ok(Value::Null)
        }
        "stop" => {
            st.load = None;
            if let Some(old) = st.playback.take() {
                st.dropped_before += old.dropped;
            }
            scr.hold_static(false);
            black(d, fx)?;
            Ok(Value::Null)
        }
        "set_property" => match arg(1)?.as_str().unwrap_or("") {
            "loop-file" => {
                st.loops = parse_loops(arg(2)?)?;
                if let Some(pb) = st.playback.as_mut() {
                    pb.set_loops(st.loops);
                }
                Ok(Value::Null)
            }
            "effect" => {
                let id = arg(2)?.as_str().ok_or("invalid value")?;
                st.effect = fx.index(id).ok_or_else(|| format!("unknown effect {id:?}"))?;
                Ok(Value::Null)
            }
            "clock" => {
                let v = arg(2)?;
                let text = v.get("text").and_then(Value::as_str).ok_or("invalid value")?;
                scr.show_clock(text, num(v, "secs", 10.0, 0.0, 60.0));
                Ok(Value::Null)
            }
            "power" => {
                if arg(2)?.as_bool().ok_or("invalid value")? {
                    screen_on(d, scr, fx)?;
                } else if d.kms.is_on() && !scr.turning_off() {
                    st.load = None;
                    if !scr.start_off(st.playback.is_some()) {
                        screen_off(st, d, scr, fx)?;
                    }
                }
                Ok(Value::Null)
            }
            "power-animation" => {
                scr.animate_power = arg(2)?.as_bool().ok_or("invalid value")?;
                Ok(Value::Null)
            }
            "static" => {
                scr.show_static(arg(2)?.as_u64().ok_or("invalid value")?.min(5000));
                Ok(Value::Null)
            }
            "label" => {
                // "text", or {"text", "secs"} (default 3 s).
                let v = arg(2)?;
                let text = v.as_str().or_else(|| v.get("text").and_then(Value::as_str)).ok_or("invalid value")?;
                scr.show_label(text, num(v, "secs", 3.0, 0.0, 60.0));
                Ok(Value::Null)
            }
            "screen-fit" => {
                let v = arg(2)?;
                let d0 = Fit::default();
                scr.fit = Fit {
                    zoom: num(v, "zoom", d0.zoom, 0.3, 2.0),
                    stretch: num(v, "stretch", d0.stretch, 0.5, 2.0),
                    x: num(v, "x", d0.x, -0.5, 0.5),
                    y: num(v, "y", d0.y, -0.5, 0.5),
                    corner: num(v, "corner", d0.corner, 0.0, 0.5),
                };
                Ok(Value::Null)
            }
            _ => Err("property not found".into()),
        },
        "get_property" => {
            let pb = st.playback.as_ref();
            let unavailable = || Err("property unavailable".to_string());
            match arg(1)?.as_str().unwrap_or("") {
                "version" => Ok(json!(format!("tube-render {}", env!("CARGO_PKG_VERSION")))),
                "path" => pb.map_or_else(unavailable, |p| Ok(json!(p.path))),
                "width" => pb.map_or_else(unavailable, |p| Ok(json!(p.width))),
                "height" => pb.map_or_else(unavailable, |p| Ok(json!(p.height))),
                "estimated-vf-fps" => pb.map_or_else(unavailable, |p| Ok(json!(p.fps() as f64))),
                "frame-drop-count" => Ok(json!(st.dropped_before + pb.map_or(0, |p| p.dropped))),
                "loop-file" => Ok(st.loops.map_or(json!("inf"), |l| if l == 0 { json!("no") } else { json!(l) })),
                "effect" => Ok(json!(fx.list[st.effect].id)),
                "power" => Ok(json!(d.kms.is_on() && !scr.turning_off())),
                _ => Err("property not found".into()),
            }
        }
        _ => Err("unsupported command".into()),
    }
}
