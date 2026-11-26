//! Daemon mode: tube's Python app drives the renderer over a Unix socket using the subset of
//! mpv's JSON IPC it already speaks, so the controller works unchanged:
//!   {"command": ["loadfile", path, "replace"], "request_id": 1}
//!   {"command": ["stop"]}
//!   {"command": ["set_property", "loop-file", "inf" | "no" | N]}
//!   {"command": ["set_property", "glsl-shaders", [] | ["/any/dir/<effect>.glsl"]]}
//!   {"command": ["get_property", name]}
//! tube's own additions (old-TV touches, see screen.rs):
//!   {"command": ["set_property", "power", true | false]}           screen signal on / off (animated)
//!   {"command": ["set_property", "power-animation", true | false]}
//!   {"command": ["set_property", "static", ms]}                    static over the picture for ms
//!   {"command": ["set_property", "label", "CH 03"]}                channel label for a few seconds
//!   {"command": ["set_property", "screen-fit", {"zoom", "stretch", "x", "y", "corner"}]}
//! Replies: {"request_id": 1, "error": "success", "data": ...}. Events go to every client:
//!   {"event": "end-file", "reason": "eof" | "error"}

use std::io::{ErrorKind, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::time::Duration;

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
    /// A loadfile is answered at once (like mpv) and the clip opened right after the replies go out,
    /// so a slow open (first-time effect warm-up, a busy Pi) never times out the caller.
    load: Option<String>,
    effect: usize,
    shaders_value: Value,
    loops: Option<u64>,
    playback: Option<Playback>,
    warmed: bool,
    dropped_before: u64,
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
        shaders_value: json!([]),
        loops: None,
        playback: None,
        warmed: false,
        dropped_before: 0,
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
            let t = std::time::Instant::now();
            match Playback::open(d, &path, o.cap_fourcc, st.loops) {
                Ok(pb) => {
                    let opened = t.elapsed();
                    if !st.warmed {
                        fx.warm_up(pb.first_texture());
                        st.warmed = true;
                    }
                    eprintln!(
                        "tube-render: playing {path} (opened in {} ms, ready in {} ms)",
                        opened.as_millis(),
                        t.elapsed().as_millis()
                    );
                    st.playback = Some(pb);
                }
                Err(e) => {
                    eprintln!("tube-render: can't play {path}: {e}");
                    black(d, &mut fx)?;
                    events.push(json!({"event": "end-file", "reason": "error", "file_error": e}));
                }
            }
        }

        // Playback.
        let mut wait = Duration::from_millis(1000);
        if let Some(pb) = st.playback.as_mut() {
            match pb.step(d, &mut scr, &mut fx, st.effect) {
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
                    black(d, &mut fx)?;
                    events.push(json!({"event": "end-file", "reason": "error"}));
                    wait = Duration::ZERO;
                }
            }
        }
        if scr.off_done() {
            screen_off(&mut st, d, &mut scr, &mut fx)?;
        } else if st.playback.is_none() && scr.busy() {
            // Static, a label or the power-off animation with no video under it: redraw at 30 fps.
            scr.frame(&mut fx, st.effect, None);
            d.present()?;
            wait = wait.min(Duration::from_millis(33));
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
            "glsl-shaders" => {
                let list = arg(2)?.as_array().ok_or("invalid value")?;
                let id = match list.first().and_then(Value::as_str) {
                    None => "none".to_string(),
                    Some(p) => Path::new(p).file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default(),
                };
                st.effect = fx.index(&id).ok_or_else(|| format!("unknown effect {id:?}"))?;
                st.shaders_value = arg(2)?.clone();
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
                scr.show_label(arg(2)?.as_str().ok_or("invalid value")?, 3.0);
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
                "mpv-version" => Ok(json!(format!("tube-render {}", env!("CARGO_PKG_VERSION")))),
                "current-vo" => Ok(json!("tube-render (GLES2 on KMS)")),
                "hwdec-current" => Ok(json!("v4l2m2m (zero-copy dma-buf)")),
                "path" => pb.map_or_else(unavailable, |p| Ok(json!(p.path))),
                "width" => pb.map_or_else(unavailable, |p| Ok(json!(p.width))),
                "height" => pb.map_or_else(unavailable, |p| Ok(json!(p.height))),
                "estimated-vf-fps" => pb.map_or_else(unavailable, |p| Ok(json!(p.fps() as f64))),
                "frame-drop-count" => Ok(json!(st.dropped_before + pb.map_or(0, |p| p.dropped))),
                "vo-delayed-frame-count" => Ok(json!(0)),
                "glsl-shaders" => Ok(st.shaders_value.clone()),
                "loop-file" => Ok(st.loops.map_or(json!("inf"), |l| if l == 0 { json!("no") } else { json!(l) })),
                "effect" => Ok(json!(fx.list[st.effect].id)),
                "power" => Ok(json!(d.kms.is_on() && !scr.turning_off())),
                _ => Err("property not found".into()),
            }
        }
        _ => Err("unsupported command".into()),
    }
}
