#!/bin/sh
# Run as root on a fresh Debian host with systemd.
set -eu
cd "$(dirname "$0")/.."
test "$(id -u)" = 0 || { echo "Run as root."; exit 1; }
app=/opt/couch-pups
data=/var/lib/couch-pups
if [ -e "$app" ] || [ -e "$data" ] || id couchpups >/dev/null 2>&1; then
    echo "Installation already exists. Use the upgrade instructions."
    exit 1
fi
apt-get update
apt-get install -y python3-venv tzdata git openssh-client
useradd --system --home-dir "$data" --shell /usr/sbin/nologin couchpups
install -d -m 755 "$app"
install -d -m 700 -o couchpups -g couchpups "$data"
cp -R desk static templates manage.py serve.py VERSION requirements.txt "$app/"
chmod -R a+rX,go-w "$app"
python3 -m venv "$app/.venv"
"$app/.venv/bin/pip" install -r "$app/requirements.txt"
for task in migrate initialize; do
    runuser -u couchpups -- env BOARD_DATA="$data" "$app/.venv/bin/python" "$app/manage.py" "$task"
done
install -m 644 deploy/couch-pups.service /etc/systemd/system/couch-pups.service
systemctl daemon-reload
systemctl enable --now couch-pups.service
echo "Read $data/setup-code and open the local service through an SSH tunnel."
