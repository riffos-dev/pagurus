#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# RiffOS Update-Server in einem frischen Debian (12/13) einrichten: Abgleich, Webserver, git-Spiegel.
# Aufruf als root im Ordner server/update-server:  sh install.sh      Mehrfach ausfuehrbar.
set -e
cd "$(dirname "$0")"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq --no-install-recommends nginx-light git rsync openssh-client python3 ca-certificates curl
id riffos-update >/dev/null 2>&1 || useradd --system --home-dir /srv/update --shell /usr/sbin/nologin riffos-update
install -d -o riffos-update -g riffos-update -m 755 /srv/update
install -d -o root -g riffos-update -m 750 /etc/riffos-update
install -m 755 riffos-update-sync /usr/local/bin/riffos-update-sync
[ -f /etc/riffos-update.conf ] || install -m 644 riffos-update.conf /etc/riffos-update.conf
install -m 644 riffos-update.service riffos-update.timer riffos-update-git.service /etc/systemd/system/
install -m 644 nginx.conf /etc/nginx/sites-available/riffos-update
ln -sf ../sites-available/riffos-update /etc/nginx/sites-enabled/riffos-update
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl daemon-reload
systemctl enable nginx riffos-update.timer riffos-update-git.service
systemctl restart nginx
systemctl start riffos-update.service          # erster Abgleich, laedt rund 800 MB
systemctl start riffos-update.timer riffos-update-git.service
echo "Fertig: http://$(hostname -I | cut -d' ' -f1)/riffos/status.json"
