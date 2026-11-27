#!/usr/bin/env python3
"""Soak logger: every INTERVAL s, one CSV row of CPU, memory, temperature, throttling and renderer stats."""
import json, os, socket, subprocess, sys, time

INTERVAL = float(sys.argv[1]) if len(sys.argv) > 1 else 30
DURATION = float(sys.argv[2]) if len(sys.argv) > 2 else 3600
OUT = sys.argv[3] if len(sys.argv) > 3 else "/var/tmp/soak.csv"
TCK = os.sysconf("SC_CLK_TCK")


def pid_of(name):
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                with open(f"/proc/{p}/cmdline", "rb") as f:
                    cmd = f.read().split(b"\0")
            except OSError:
                continue
            if name == "render" and cmd[0].endswith(b"tube-render"):
                return int(p)
            if name == "app" and b"-m" in cmd and b"tube" in cmd and cmd[0].endswith(b"python3"):
                return int(p)
    return None


def proc_ticks(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            parts = f.read().rsplit(")", 1)[1].split()
        return int(parts[11]) + int(parts[12])
    except (OSError, TypeError):
        return None


def rss_kb(pid):
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except (OSError, TypeError):
        pass
    return None


def sys_ticks():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    return sum(v), v[3] + v[4]


def mem_available_mb():
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024


def read_int(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return -1


def undervolt():
    """1 while the firmware reports under-voltage (vcgencmd needs the video group; this sysfs file doesn't)."""
    base = "/sys/devices/platform/soc/soc:firmware/raspberrypi-hwmon/hwmon"
    try:
        return read_int(f"{base}/{os.listdir(base)[0]}/in0_lcrit_alarm")
    except OSError:
        return -1


def renderer(props):
    out = {}
    try:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(2)
        s.connect("/run/tube/render.sock")
        for i, p in enumerate(props):
            s.sendall((json.dumps({"command": ["get_property", p], "request_id": i}) + "\n").encode())
        buf = b""
        deadline = time.time() + 2
        while len(out) < len(props) and time.time() < deadline:
            buf += s.recv(65536)
            *lines, buf = buf.split(b"\n")
            for line in lines:
                m = json.loads(line)
                if "request_id" in m:
                    out[props[m["request_id"]]] = m.get("data") if m.get("error") == "success" else None
        s.close()
    except Exception as e:
        out["err"] = str(e)
    return out


def main():
    cols = "time,elapsed_s,sys_cpu,render_cpu,app_cpu,render_rss_mb,app_rss_mb,mem_avail_mb,temp_c,undervolt,playing,drops,effect,arm_mhz"
    new = not os.path.exists(OUT)
    f = open(OUT, "a", buffering=1)
    if new:
        f.write(cols + "\n")
    start = time.time()
    last = None
    while time.time() - start < DURATION:
        rp, ap = pid_of("render"), pid_of("app")
        now = time.time()
        st, si = sys_ticks()
        rt, at = proc_ticks(rp), proc_ticks(ap)
        if last:
            dt = now - last[0]
            sys_cpu = 100 * (1 - (si - last[2]) / max(1, st - last[1]))
            r_cpu = 100 * (rt - last[3]) / TCK / dt if rt is not None and last[3] is not None else -1
            a_cpu = 100 * (at - last[4]) / TCK / dt if at is not None and last[4] is not None else -1
            r = renderer(["width", "frame-drop-count", "glsl-shaders"])
            shaders = r.get("glsl-shaders") or []
            effect = os.path.basename(shaders[0]).rsplit(".", 1)[0] if shaders else "none"
            row = [
                time.strftime("%H:%M:%S"), f"{now - start:.0f}", f"{sys_cpu:.1f}", f"{r_cpu:.1f}", f"{a_cpu:.1f}",
                f"{(rss_kb(rp) or 0) / 1024:.1f}", f"{(rss_kb(ap) or 0) / 1024:.1f}", str(mem_available_mb()),
                f"{read_int('/sys/class/thermal/thermal_zone0/temp') / 1000:.1f}", str(undervolt()),
                "1" if r.get("width") else "0", str(r.get("frame-drop-count")), effect,
                str(read_int("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq") // 1000),
            ]
            f.write(",".join(row) + "\n")
        last = (now, st, si, rt, at)
        time.sleep(INTERVAL)


main()
