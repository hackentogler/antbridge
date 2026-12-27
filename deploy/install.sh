#!/bin/bash
# Run as the workspace owner. Only system installation steps use sudo.
set -euo pipefail
cd "$(dirname "$0")/.."
if (( EUID == 0 )); then echo "Run as your regular user." >&2; exit 1; fi
getent group antusb >/dev/null
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m pip check
diff -u requirements.lock <(.venv/bin/python -m pip freeze | LC_ALL=C sort)
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
# Build offline using the versions tested on this Pi.
python3 -m venv --without-pip "$stage/.venv"
site=$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
dest=$("$stage/.venv/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
cp -R "$site"/{dbus_fast,openant,usb,dbus_fast-*.dist-info,openant-*.dist-info,pyusb-*.dist-info} "$dest/"
mkdir "$stage/antbridge"
cp antbridge/*.py "$stage/antbridge/"
(cd "$stage" && .venv/bin/python -B -c 'import antbridge.ble, openant.devices.fitness_equipment, usb.core')
if [[ ${1:-} == --check ]]; then exit 0; fi
sudo -v
if ! id antbridge >/dev/null 2>&1; then
    sudo useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin antbridge
fi
target=/opt/antbridge
if [[ -e $target && ! -f $target/.managed-by-antbridge ]]; then
    echo "Refusing to replace unmanaged $target" >&2
    exit 1
fi
sudo install -d -m 0755 "$target"
sudo touch "$target/.managed-by-antbridge"
sudo systemctl stop antbridge.service 2>/dev/null || ! systemctl is-active --quiet antbridge.service
sudo rm -rf -- "$target/.venv" "$target/antbridge"
sudo cp -R --no-preserve=ownership "$stage/.venv" "$stage/antbridge" "$target/"
sudo chmod -R u=rwX,go=rX "$target"
sudo install -m 0644 deploy/antbridge.service /etc/systemd/system/antbridge.service
sudo systemd-analyze verify /etc/systemd/system/antbridge.service
sudo systemctl daemon-reload
sudo systemctl enable antbridge.service
sudo systemctl restart antbridge.service
sleep 5
sudo systemctl status --no-pager antbridge.service
