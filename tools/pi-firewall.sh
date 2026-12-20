#!/bin/bash
# Lets only the local network connect to the Pi (panel, SSH). Run on the Pi:  sudo bash pi-firewall.sh
# Outgoing connections (YouTube downloads, updates, clock) are not affected. Works with the overlay on or off.
# Undo:  sudo systemctl disable --now nftables   (read-only card: also remove its link under /media/root-ro)
set -euo pipefail

LOWER=/media/root-ro
OVERLAY=no
if grep -q "overlayroot=tmpfs" /proc/cmdline && mountpoint -q "$LOWER"; then OVERLAY=yes; fi

tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
cat > "$tmp" <<'EOF'
#!/usr/sbin/nft -f
# tube: new connections are accepted from local addresses only (tools/pi-firewall.sh).
flush ruleset

table inet tube {
	chain input {
		type filter hook input priority filter; policy accept;
		ct state established,related accept
		iif lo accept
		ip saddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16 } accept
		ip6 saddr { fe80::/10, fc00::/7 } accept
		meta l4proto { icmp, ipv6-icmp } accept
		reject with icmpx admin-prohibited
	}
}
EOF
/usr/sbin/nft -c -f "$tmp"  # check before installing anything

LINK=/etc/systemd/system/sysinit.target.wants/nftables.service
if [ "$OVERLAY" = yes ]; then
    mount -o remount,rw "$LOWER"
    install -m 755 "$tmp" "$LOWER/etc/nftables.conf"
    mkdir -p "$LOWER$(dirname "$LINK")"
    ln -sf /usr/lib/systemd/system/nftables.service "$LOWER$LINK"
    sync
    mount -o remount,ro "$LOWER" 2>/dev/null || echo "(the SD card stays writable until the next reboot)"
fi
install -m 755 "$tmp" /etc/nftables.conf
systemctl enable nftables
systemctl restart nftables
echo "Done: only the local network can connect."
