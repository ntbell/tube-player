#!/bin/bash
# Makes the Pi safe to unplug at any time. Run once on the Pi:  sudo bash pi-readonly.sh
#   - The SD card becomes read-only (Raspberry Pi OS's overlay mode): the system runs from it, but
#     every change goes to RAM and is gone after a reboot, so a power cut can't damage it.
#   - tube's own data (settings, schedule, clip list, thumbnails) moves to the USB drive, which
#     already holds the clips and YouTube cache: /mnt/usb/tube/state, mounted at /var/lib/tube.
#     tube won't start without the USB drive.
#   - tube-persist copies a deploy (/opt/tube) onto the SD card itself, then reboots;
#     deploy.ps1 runs it (sudoers lets your account run it without a password).
# Takes effect after a reboot. Undo:  sudo mount -o remount,rw /boot/firmware, delete
# "overlayroot=tmpfs:recurse=0 " from /boot/firmware/cmdline.txt, reboot; then (now writable) remove the
# /var/lib/tube line from /etc/fstab, copy /mnt/usb/tube/state back, and drop ",ro" for /boot/firmware.
set -euo pipefail

if grep -q "overlayroot=tmpfs" /proc/cmdline; then
    echo "The overlay is already active; turn it off first (raspi-config nonint do_overlayfs 1, reboot)."
    exit 1
fi
mountpoint -q /mnt/usb || { echo "Plug in and mount the USB drive (/mnt/usb) first."; exit 1; }

# 1. tube's data onto the USB drive.
STATE=/mnt/usb/tube/state
if ! grep -q " /var/lib/tube " /etc/fstab; then
    systemctl stop tube
    mkdir -p "$STATE"
    cp -a /var/lib/tube/. "$STATE/"
    chown tube:tube "$STATE"
    mv /var/lib/tube /var/lib/tube.sd-copy && mkdir /var/lib/tube && chown tube:tube /var/lib/tube
    echo "$STATE  /var/lib/tube  none  bind,nofail,x-systemd.requires-mounts-for=/mnt/usb  0  0" >> /etc/fstab
    systemctl daemon-reload
    mount /var/lib/tube
    rm -rf /var/lib/tube.sd-copy
fi
mkdir -p /etc/systemd/system/tube.service.d
cat > /etc/systemd/system/tube.service.d/usb.conf <<'EOF'
# tube's data lives on the USB drive (the SD card is read-only): don't start without it.
[Unit]
RequiresMountsFor=/var/lib/tube /mnt/usb
EOF

# 2. Copying deploys onto the read-only SD card.
cat > /usr/local/sbin/tube-persist <<'EOF'
#!/bin/sh
# Copies the app (/opt/tube) from the running system onto the read-only SD card, so a deploy\n# survives a reboot. Does nothing when the overlay is off.
set -e
LOWER=/media/root-ro
grep -q "overlayroot=tmpfs" /proc/cmdline && mountpoint -q "$LOWER" || { echo "tube-persist: overlay off, nothing to do"; exit 0; }
readonly_again() {
    sync
    if mount -o remount,ro "$LOWER" 2>/dev/null; then
        return 0
    fi
    # A running program still has replaced files open (deploy.ps1 restarts tube first to avoid this).
    echo "tube-persist: WARNING: the SD card stays writable until the next reboot (old files still open)"
    return 1
}
mount -o remount,rw "$LOWER"
trap 'readonly_again || true' EXIT
# Only the app: after a swap the running system sees the replaced folder as empty until a reboot,
# so copying anything else (like /etc/tube) a second time could wipe it on the card.
for f in /opt/tube/bin/tube-render /opt/tube/tube/__main__.py /opt/tube/render/shaders/crt.frag; do
    [ -s "$f" ] || { echo "tube-persist: $f is missing; not saving (reboot the Pi and deploy again)"; exit 1; }
done
for d in /opt/tube; do
    rm -rf "$LOWER$d.new"
    cp -a "$d" "$LOWER$d.new"
    rm -rf "$LOWER$d.old"
    [ -e "$LOWER$d" ] && mv "$LOWER$d" "$LOWER$d.old"
    mv "$LOWER$d.new" "$LOWER$d"
    rm -rf "$LOWER$d.old"
done
trap - EXIT
echo "tube-persist: saved /opt/tube to the SD card"
if [ "${1:-}" = "--reboot" ]; then
    # The overlay pins every replaced file it had read, so the card can't go read-only again
    # until a reboot; rebooting also starts the new version cleanly.
    sync
    echo "tube-persist: rebooting (back in about a minute and a half)"
    systemctl reboot
    exit 0
fi
readonly_again || true
EOF
chmod 755 /usr/local/sbin/tube-persist
DEV_USER="${DEV_USER:-${SUDO_USER:-}}"
if [ -n "$DEV_USER" ] && [ "$DEV_USER" != root ] && ! grep -q tube-persist /etc/sudoers.d/tube-dev 2>/dev/null; then
    echo "$DEV_USER ALL=(root) NOPASSWD: /usr/local/sbin/tube-persist" >> /etc/sudoers.d/tube-dev
    visudo -cf /etc/sudoers.d/tube-dev
fi

# Swap: Raspberry Pi OS backs its compressed RAM swap with a file on the SD card, which can't be set
# up on a read-only card, and then there's no swap at all (heavy work can run the Pi out of memory).
mkdir -p /etc/rpi/swap.conf.d
printf '# tube: the SD card is read-only, so no swap file: compressed RAM swap only.\n[Main]\nMechanism=zram\n' \
    > /etc/rpi/swap.conf.d/tube.conf

# 3. Read-only SD card: root through the overlay, the boot partition plain read-only.
raspi-config nonint enable_bootro
raspi-config nonint do_overlayfs 0
# Overlay only the SD card: by default overlayroot also puts a RAM layer over every other fstab
# mount, so the USB drive would never really mount (tube would start with empty data).
mount -o remount,rw /boot/firmware 2>/dev/null || true
sed -i 's/overlayroot=tmpfs /overlayroot=tmpfs:recurse=0 /' /boot/firmware/cmdline.txt
grep -q "overlayroot=tmpfs:recurse=0" /boot/firmware/cmdline.txt
systemctl daemon-reload
echo "Done. Reboot to start read-only:  sudo reboot"
