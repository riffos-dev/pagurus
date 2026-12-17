# Pagurus UPnP-Dienst (BETA): miniupnpd (UPnP-IGD v1/v2, optional NAT-PMP/PCP) fuer ein eigenes LAN/VLAN der Cloud
FROM alpine:3.20
RUN apk add --no-cache miniupnpd iptables iptables-legacy iproute2 python3
WORKDIR /app
COPY pagurus_upnp.py ./
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
STOPSIGNAL SIGTERM
CMD ["python3", "-I", "/app/pagurus_upnp.py"]
