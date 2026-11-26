#!/bin/bash
# Keeps the Pi's Wi-Fi awake (no power saving), so the panel answers at once and connections don't
# drop; a well-known problem on the Pi Zero W. Costs a few tenths of a watt. Run on the Pi:
#   sudo bash pi-wifi-awake.sh
# Works with the read-only SD card too (writes the setting onto the card as well).
# Undo: delete /etc/NetworkManager/conf.d/tube-wifi-awake.conf (on the card: /media/root-ro/...).
set -euo pipefail

CONF=/etc/NetworkManager/conf.d/tube-wifi-awake.conf
write() {
    mkdir -p "$(dirname "$1")"
    printf '# tube: keep Wi-Fi awake (2 = power saving off)\n[connection]\nwifi.powersave = 2\n' > "$1"
}

write "$CONF"
LOWER=/media/root-ro
if grep -q "overlayroot=tmpfs" /proc/cmdline && mountpoint -q "$LOWER"; then
    mount -o remount,rw "$LOWER"
    write "$LOWER$CONF"
    sync
    mount -o remount,ro "$LOWER" || echo "Note: the SD card stays writable until the next reboot."
fi
# Applies on the next reboot or reconnect; reconnecting now would drop this SSH session.
echo "Wi-Fi power saving is off from the next reboot."
