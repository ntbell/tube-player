# Setting up the Pi

For a Raspberry Pi Zero W with Raspberry Pi OS Lite (32-bit), an 800×600 screen on HDMI, and a USB drive.
Steps 1–4 are needed; the rest are optional and can be done later, read-only last.

## 1. Install

```sh
sudo apt install -y ffmpeg avahi-daemon python3
sudo curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o /usr/local/bin/yt-dlp
sudo chmod a+rx /usr/local/bin/yt-dlp
sudo hostnamectl set-hostname tube                          # reachable as tube.local
sudo raspi-config nonint do_change_timezone <Region/City>   # the schedule uses it
sudo useradd --system --create-home --home-dir /var/lib/tube tube
sudo mkdir -p /opt/tube /etc/tube
sudo cp config.example.json /etc/tube/config.json && sudoedit /etc/tube/config.json   # set "password"
sudo cp deploy/tube.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable tube
sudo bash tools/pi-dev-access.sh                            # lets your account deploy and restart tube
```

Then deploy from your computer (`tools/deploy.ps1`) and open http://tube.local.

## 2. USB drive

Clips, tube's data and the logs live here. Format it ext4 and add to `/etc/fstab`:

```
UUID=<uuid>  /mnt/usb  ext4  defaults,noatime,nofail,x-systemd.device-timeout=60s  0  2
```

```sh
sudo mount /mnt/usb && sudo mkdir /mnt/usb/tube && sudo chown tube: /mnt/usb/tube
```

## 3. Keep the name tube.local

Add `publish-aaaa-on-ipv4=no` under `[publish]` in `/etc/avahi/avahi-daemon.conf`, then
`sudo systemctl restart avahi-daemon`. Without it, the router's IPv6 address arriving just after boot can make
avahi mistake its own announcement for another device and rename the Pi `tube-2.local` (about one boot in six).

## 4. Clean boot

Nothing but black until the first clip. In `/boot/firmware/cmdline.txt` change `console=tty1` to `console=tty3`
and add `quiet loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0 systemd.show_status=false
rd.udev.log_level=3`. Add `disable_splash=1` to `/boot/firmware/config.txt`. Then
`sudo systemctl disable getty@tty1` (no login prompt on the screen; SSH still works).

## 5. Knob

A KY-040-style rotary encoder:

| Encoder | Pi pin |
|---|---|
| + | 1 (3.3 V, not 5 V) |
| GND | 9 |
| CLK | 11 (GPIO 17) |
| DT | 15 (GPIO 22) |
| SW | unused |

Add `dtoverlay=rotary-encoder,pin_a=17,pin_b=22,relative_axis=1,steps-per-period=2` to
`/boot/firmware/config.txt` and reboot. In Settings → Knob, set the device to
`/dev/input/by-path/platform-rotary@11-event` and turn it on. A knob geared to the encoder sends several steps
per click: set "Steps that must agree per click" to 2 so a stray step when you reverse is ignored.

If clicks register in random directions, CLK and DT are flipping together: almost always a loose jumper.

## 6. Wi-Fi

`sudo bash tools/pi-wifi-awake.sh` turns Wi-Fi power saving off, so the panel answers at once.

## 7. Firewall

`sudo bash tools/pi-firewall.sh` lets only your local network connect to the Pi, SSH included. Downloads still work.

## 8. Read-only SD card (last)

`sudo bash tools/pi-readonly.sh && sudo reboot` makes the card read-only, so a power cut can't damage it, and
moves tube's data to the USB drive. After that, changes outside the USB drive vanish on reboot; deploys save
themselves to the card and reboot. Then `sudo bash tools/pi-usb-extras.sh && sudo reboot` keeps yt-dlp (updated
weekly) and the system logs (at most 50 MB) on the USB drive.

System updates: don't automate them. The read-only card discards them, and a new kernel or graphics driver can
break playback. Once or twice a year, copy the card, turn the overlay off, update, check the picture, turn it back on.

## Troubleshooting

- **A drive outside `/mnt`:** add it to `ReadWritePaths=` in `tube.service`; tube can't write anywhere else.
- **Logs:** `journalctl -u tube` (`-b -1` for the boot before).
- **Effects, fps and dropped frames:** `sudo -u tube python3 -m tube.diagnose /etc/tube/config.json`.
- **Screen shows "No signal" instead of going dark:** set Settings → Screen commands to something that switches
  it (a relay, for example). They run commands, so first allow them in the config file
  (`"allow_advanced_settings": true`).
- **Conversions fail with the hardware encoder:** set `transcode.video_args` to
  `["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28"]`.
