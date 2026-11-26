# Builds tube-render and installs it, the effect shaders and the Python app on the Pi, then restarts tube.
#   .\tools\deploy.ps1            # everything
#   .\tools\deploy.ps1 -NoBuild   # skip the Rust build (Python/shader changes only)
# Needs: ssh alias "pi" (key login), and tools/pi-dev-access.sh run once on the Pi.
# The previous app is kept on the Pi as /opt/tube/tube.prev and /opt/tube/bin/tube-render.prev.
# With the read-only SD card (tools/pi-readonly.sh) the deploy is saved to the card and the Pi reboots.
param([switch]$NoBuild)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
. "$PSScriptRoot\env.ps1"

if (-not $NoBuild) {
    Push-Location "$root\render"
    cargo zigbuild --release --target arm-unknown-linux-gnueabihf.2.36
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "build failed" }
    Pop-Location
}

$stage = Join-Path ([IO.Path]::GetTempPath()) "tube-deploy"
Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$stage\bin", "$stage\shaders" | Out-Null
Copy-Item "$root\render\target\arm-unknown-linux-gnueabihf\release\tube-render" "$stage\bin\"
Copy-Item "$root\render\shaders\*.frag" "$stage\shaders\"
tar -C $root --exclude=__pycache__ -czf "$stage\app.tgz" tube
if ($LASTEXITCODE -ne 0) { throw "packing the app failed" }

ssh pi "rm -rf /tmp/tube-deploy && mkdir -p /tmp/tube-deploy"
scp -q -r "$stage\bin" "$stage\shaders" "$stage\app.tgz" pi:/tmp/tube-deploy/
if ($LASTEXITCODE -ne 0) { throw "copying to the Pi failed" }

$remote = @'
set -e
cd /tmp/tube-deploy
mkdir -p /opt/tube/bin /opt/tube/render
[ -f /opt/tube/bin/tube-render ] && cp -p /opt/tube/bin/tube-render /opt/tube/bin/tube-render.prev
install -m 755 bin/tube-render /opt/tube/bin/tube-render.new && mv -f /opt/tube/bin/tube-render.new /opt/tube/bin/tube-render
rm -rf /opt/tube/render/shaders.new && cp -r shaders /opt/tube/render/shaders.new
rm -rf /opt/tube/render/shaders && mv /opt/tube/render/shaders.new /opt/tube/render/shaders
rm -rf /opt/tube/tube.new && mkdir /opt/tube/tube.new && tar -xzf app.tgz -C /opt/tube/tube.new --strip-components=1
rm -rf /opt/tube/tube.prev && mv /opt/tube/tube /opt/tube/tube.prev && mv /opt/tube/tube.new /opt/tube/tube
find /opt/tube/tube /opt/tube/render /opt/tube/bin -user "$(id -un)" -exec chmod g+rwX,o+rX {} +
if grep -q "overlayroot=tmpfs" /proc/cmdline; then
    # Read-only SD card (tools/pi-readonly.sh): the copy above lives in RAM; save it to the card and
    # reboot (the card can only go read-only again after a reboot).
    sudo -n /usr/local/sbin/tube-persist --reboot
    exit 0
fi
sudo -n systemctl restart tube
sleep 4
echo "tube service: $(systemctl is-active tube)"
journalctl -u tube -n 6 --no-pager -o cat
'@
# PowerShell adds a CRLF when piping to a native program, so strip CRs on the Pi side.
$remote | ssh pi "tr -d '\r' | bash -s"
