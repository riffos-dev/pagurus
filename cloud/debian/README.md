# Pagurus Cloud – Debian automatisch installieren

Für einen eigenen kleinen Rechner als Cloud-Server (Mini-PC, Thin Client, Signage-Player wie AOpen DE3450 …):
Stick einstecken, starten, warten. Debian wird ohne Rückfragen installiert, nach dem ersten Neustart installiert
sich die Pagurus Cloud von selbst (`install.sh --native`).

> **Achtung:** Die automatische Installation löscht die erste fest eingebaute Festplatte ohne Rückfrage.
> Den Stick nur in den Rechner stecken, der Cloud-Server werden soll.

| Datei | Zweck |
|---|---|
| `preseed.cfg` | Antworten für den Debian-Installer: Deutsch, DHCP, ganze Platte, SSH-Server, Benutzer `cloud` mit sudo |
| `firstboot.sh` | Dienst `pagurus-firstboot`: installiert beim ersten Start die Cloud, wiederholt bei Fehlern beim nächsten Neustart |
| `build-iso.sh` | Baut aus dem offiziellen Debian-netinst-ISO ein Stick-Image, das alles ohne Eingabe erledigt |

## Weg 1: fertiges ISO bauen (empfohlen)

Auf einem Linux-Rechner (Debian/Ubuntu, WSL oder Proxmox-Shell):

```bash
sudo apt install xorriso cpio curl openssl
git clone --depth 1 https://github.com/riffos-dev/pagurus
cd pagurus/cloud/debian
./build-iso.sh
```

Das Skript lädt das aktuelle Debian-netinst-ISO (mit Prüfsummen-Kontrolle), fragt das Passwort für den Benutzer
`cloud` und schreibt `pagurus-cloud-debian.iso`. Das ISO mit Rufus (DD-Modus), balenaEtcher oder `dd` auf einen
Stick schreiben.

Optionen (`./build-iso.sh --help`):

| Option | Wirkung |
|---|---|
| `--password PW` | Passwort für `cloud` vorgeben (leer = der Installer fragt danach) |
| `--hostname NAME` | Rechnername (Standard `pagurus-cloud`) |
| `--cloud-password PW` | Passwort der Weboberfläche (sonst zufällig) |
| `--docker` | Cloud mit Docker statt nativ (systemd) |
| `--demo` | Demo-Geräte einschalten |
| `--no-matter` | ohne Matter-Bridge (nur nativ) |
| `--timeout SEK` | Wartezeit im Bootmenü (Standard 10, `0` = auf Auswahl warten) |
| `--iso DATEI` | vorhandenes netinst-ISO nehmen statt laden |

Das Bootmenü (BIOS und UEFI) bekommt als ersten Eintrag „Pagurus Cloud automatisch installieren“, der nach der
Wartezeit startet. Die normalen Debian-Einträge bleiben darunter erhalten.

## Weg 2: normales Debian-ISO, preseed aus dem Netz

Ohne eigenes ISO: Debian-netinst-Stick starten, *Advanced options → Automated install* wählen und als Adresse
eingeben:

```
https://raw.githubusercontent.com/riffos-dev/pagurus/main/cloud/debian/preseed.cfg
```

Sprache, Tastatur und alles Weitere kommen aus der Datei; gefragt wird nur nach dem Passwort für `cloud`.
Der Rechnername kann dabei `debian` bleiben, weil das Netz vor dem Laden der Datei eingerichtet wird.

## Was danach passiert

1. Debian installiert sich (je nach Internet 10–20 Minuten) und startet neu – **Stick dann abziehen**,
   falls der Rechner sonst wieder davon startet.
2. Beim ersten Start installiert `pagurus-firstboot` die Cloud. Der Fortschritt läuft auf dem Bildschirm mit,
   danach steht über der Anmeldung die Adresse, z. B. `Pagurus Cloud: http://192.168.0.50:8080`.
3. Anmelden per SSH (PuTTY) als `cloud`. Zugangsdaten der Cloud (Weboberfläche, MQTT):
   `sudo cat /opt/pagurus/cloud/.env`.

Hilfreich:
- `journalctl -u pagurus-firstboot` – Verlauf der Cloud-Installation
- `sudo pagurus-cloud status` – läuft alles?
- Ging die Cloud-Installation schief (z. B. kein Internet), versucht sie es beim nächsten Neustart erneut.
  Von Hand: `sudo systemctl start pagurus-firstboot`.

## Hinweise zur Hardware

- Im BIOS **„Restore on AC Power Loss“ → Power On** einstellen, damit der Server nach Stromausfall startet.
- Feste IP am besten per DHCP-Reservierung im Router; die Cloud nennt den Geräten die IP, die sie beim
  Installieren hatte (`PUBLIC_BROKER` in der `.env`).
- Gewählt wird die erste Platte, die nicht als Wechseldatenträger gilt und nicht der Installations-Stick ist.
  Hängen mehrere feste Platten dran (oder meldet sich eine USB-SSD als fest), vorher abklemmen.
