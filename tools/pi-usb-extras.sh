#!/bin/bash
# Things that need to survive reboots on a read-only SD card, kept on the USB drive. Run on the Pi:
#   sudo bash pi-usb-extras.sh    (then reboot; works with the overlay on or off)
#   - yt-dlp lives at /mnt/usb/tube/bin/yt-dlp (owned by tube) and updates itself once a week and
#     shortly after every boot, so YouTube keeps working as YouTube changes.
#   - The system logs live in /mnt/usb/journal (at most 50 MB), so they survive a reboot or crash.
set -euo pipefail
mountpoint -q /mnt/usb || { echo "Mount the USB drive (/mnt/usb) first."; exit 1; }

LOWER=/media/root-ro
OVERLAY=no
if grep -q "overlayroot=tmpfs" /proc/cmdline && mountpoint -q "$LOWER"; then
    OVERLAY=yes
    mount -o remount,rw "$LOWER"
fi
# Writes a file to the running system and, with the overlay on, onto the SD card too.
put() {  # put <path> <mode> < content
    local tmp; tmp=$(mktemp); cat > "$tmp"
    install -D -m "$2" "$tmp" "$1"
    if [ "$OVERLAY" = yes ]; then install -D -m "$2" "$tmp" "$LOWER$1"; fi
    rm -f "$tmp"
}
add_fstab() {  # add_fstab <line> <mount point>
    for f in /etc/fstab $([ "$OVERLAY" = yes ] && echo "$LOWER/etc/fstab"); do
        grep -q " $2 " "$f" || echo "$1" >> "$f"
    done
}

# 1. yt-dlp on the USB drive, kept up to date.
install -d -o tube -g tube /mnt/usb/tube/bin
if [ ! -x /mnt/usb/tube/bin/yt-dlp ]; then
    if [ -x /usr/local/bin/yt-dlp ]; then
        install -o tube -g tube -m 755 /usr/local/bin/yt-dlp /mnt/usb/tube/bin/yt-dlp
    else
        curl -fsSL https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o /mnt/usb/tube/bin/yt-dlp
        chown tube:tube /mnt/usb/tube/bin/yt-dlp && chmod 755 /mnt/usb/tube/bin/yt-dlp
    fi
fi
put /etc/systemd/system/tube-ytdlp-update.service 644 <<'EOF'
[Unit]
Description=Update yt-dlp on the USB drive (YouTube changes often)
Wants=network-online.target
After=network-online.target time-sync.target
RequiresMountsFor=/mnt/usb
[Service]
Type=oneshot
User=tube
Nice=19
ExecStart=/mnt/usb/tube/bin/yt-dlp -U
EOF
put /etc/systemd/system/tube-ytdlp-update.timer 644 <<'EOF'
[Unit]
Description=Update yt-dlp weekly and soon after each boot
[Timer]
OnBootSec=15min
OnCalendar=weekly
RandomizedDelaySec=1h
[Install]
WantedBy=timers.target
EOF
for root in "" $([ "$OVERLAY" = yes ] && echo "$LOWER"); do
    mkdir -p "$root/etc/systemd/system/timers.target.wants"
    ln -sf /etc/systemd/system/tube-ytdlp-update.timer "$root/etc/systemd/system/timers.target.wants/"
done
# Point tube at it (the config file, on the card when the overlay is on).
CFG=/etc/tube/config.json; [ "$OVERLAY" = yes ] && CFG="$LOWER/etc/tube/config.json"
python3 - "$CFG" <<'EOF'
import json, os, shutil, sys
p = sys.argv[1]
c = json.load(open(p))
c.setdefault("youtube", {})["yt_dlp"] = "/mnt/usb/tube/bin/yt-dlp"
tmp = p + ".tmp"
json.dump(c, open(tmp, "w"), indent=2)
shutil.copymode(p, tmp); st = os.stat(p); os.chown(tmp, st.st_uid, st.st_gid)
os.replace(tmp, p)
EOF
if [ "$OVERLAY" = yes ]; then cp -p "$CFG" /etc/tube/config.json; fi

# 2. System logs on the USB drive, capped.
install -d -m 2755 -o root -g systemd-journal /mnt/usb/journal
add_fstab "/mnt/usb/journal  /var/log/journal  none  bind,nofail,x-systemd.requires-mounts-for=/mnt/usb  0  0" /var/log/journal
put /etc/systemd/journald.conf.d/tube.conf 644 <<'EOF'
# tube: logs are kept on the USB drive (/mnt/usb/journal, bound to /var/log/journal); cap their size.
[Journal]
Storage=auto
SystemMaxUse=50M
EOF

sync
if [ "$OVERLAY" = yes ]; then
    mount -o remount,ro "$LOWER" 2>/dev/null || echo "(the SD card stays writable until the reboot)"
fi
systemctl daemon-reload
echo "Done. Reboot to start using them:  sudo reboot"
