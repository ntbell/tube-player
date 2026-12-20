# tools

| Script | Runs on | What it does |
|---|---|---|
| `env.ps1` | Windows | Puts Rust, zig and cargo-zigbuild on PATH (dot-source it). |
| `deploy.ps1` | Windows | Builds the renderer, installs it with the shaders and app in `/opt/tube`, restarts tube. `-NoBuild` skips the Rust build. Needs an SSH alias `pi`. |
| `pi-dev-access.sh` | Pi, once | Lets your account deploy and restart tube without a password. |
| `pi-wifi-awake.sh` | Pi, once | Turns Wi-Fi power saving off. |
| `pi-firewall.sh` | Pi, once | Lets only the local network connect (panel and SSH); outgoing connections still work. |
| `pi-readonly.sh` | Pi, once | Makes the SD card read-only and moves tube's data to the USB drive. |
| `pi-usb-extras.sh` | Pi, once | Keeps yt-dlp (self-updating) and the system logs on the USB drive. |
| `soak.py` | Pi | Logs CPU, memory, temperature and renderer stats to CSV, for long runs. |

The Pi scripts run with `sudo bash tools/<script>`; see [docs/setup.md](../docs/setup.md) for the order.
