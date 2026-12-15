# Pagurus Druckdienst: CUPS als Warteschlange vor den Netzwerkdruckern, AirPrint per Avahi (mDNS)
FROM debian:bookworm-slim
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      cups cups-client cups-filters cups-ipp-utils cups-bsd avahi-daemon dbus libnss-mdns \
      python3 iproute2 ghostscript poppler-utils ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && sed -i 's/^#\?enable-dbus=.*/enable-dbus=yes/; s/^#\?publish-workstation=.*/publish-workstation=no/' /etc/avahi/avahi-daemon.conf \
 && cp -a /etc/cups /etc/cups.dist
WORKDIR /app
COPY pagurus_drucker.py entrypoint.sh ./
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
EXPOSE 631
CMD ["sh", "/app/entrypoint.sh"]
