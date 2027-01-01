# RiffOS Update-Server

Stellt Firmware, Pagurus Cloud und die Android-Apps vom eigenen Server bereit. Gebaut wird weiter von GitHub Actions; der
Server gleicht alle 10 Minuten ab, prüft jede Datei gegen ihre SHA-256 und schaltet erst dann auf den neuen Stand um.
Schlägt ein Abgleich fehl, bleibt der bisherige Stand stehen.

| Adresse | Inhalt | Wer fragt |
| --- | --- | --- |
| `/riffos/update.json`, `/riffos/update/<variante>.json`, `/riffos/bin/` | Firmware | Cloud, Geräte |
| `/riffos/cloud/app/version.json`, `/riffos/cloud.tar.gz` | Pagurus Cloud | Cloud |
| `/release/app.json`, `/release/riffbeat.json`, `/release/riffsdr.json`, `/release/tv/*.json` + APKs | Apps | Handy, Fernseher |
| `/riffos/status.json` | letzter Abgleich, Versionen | Überwachung |
| `git://<server>/pagurus.git` | Repo, Branch main | Cloud als git-Klon |

## Einrichten
1. Debian-Container (1 Kern, 512 MB RAM, 8 GB Platte), diesen Ordner hineinkopieren, als root `sh install.sh`.
2. In `cloud/.env`: `UPDATE_BASE=http://<server>/riffos/,https://pagurus.dakonet.de/riffos/` und bei einer
   Installation als git-Klon `UPDATE_GIT=git://<server>/pagurus.git`, danach `docker compose up -d`.
   GitHub bleibt immer die letzte Reserve, auch wenn der Abgleich länger als einen Tag stillsteht.

## Von außen erreichbar
Der Server zu Hause braucht keine Portfreigabe: Er schiebt jeden neuen Stand per rsync auf einen öffentlichen Webserver
(`PUSH` in `/etc/riffos-update.conf`, Schlüssel `/etc/riffos-update/push_key`, Hostkey in `/etc/ssh/ssh_known_hosts`).
Dort den Schlüssel auf den Ordner beschränken, in `authorized_keys`:

    restrict,command="/usr/bin/rrsync -wo /srv/riffos-update" ssh-ed25519 …

## Handy-App
Sie liegt im privaten Repo. Mit einem nur lesenden Deploy-Key (`PRIVATE_REPO`) kommt sie direkt von dort, sonst vom
bisherigen Update-Server (`APP_SEED`).

Nachsehen: `systemctl status riffos-update.timer`, `journalctl -u riffos-update`. Sofort abgleichen:
`systemctl start riffos-update`.
