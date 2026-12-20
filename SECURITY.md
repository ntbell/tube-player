# Security

tube is made for a home network you trust. Don't put it on the internet (port forwarding, tunnels, a public proxy):
it has one shared password and no HTTPS, and a proxy on the local network bypasses the LAN-only check.

What protects it:

- **Panel:** local addresses only, rate-limited sign-in, signed cookies, two devices at a time. Settings that
  run commands are locked unless the config file allows them.
- **Uploads:** ffmpeg only accepts real video files, not playlists that point at other files.
- **Service** (`deploy/tube.service`): an ordinary user that can only write to its own data and `/mnt`.
- **Pi** (`tools/pi-firewall.sh`): only the local network can connect, SSH included.

Found a problem? Report it privately from this repository's **Security** tab ("Report a vulnerability").
