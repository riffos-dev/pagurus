# Pagurus VPN-Dienst (BETA): WireGuard-Server fuer die Cloud.
# Kernel-WireGuard, wenn das Modul auf dem Host geladen ist – sonst wireguard-go (Userspace, braucht /dev/net/tun).
FROM golang:1.23-alpine AS wggo
ARG WG_GO_VERSION=0.0.20250522
RUN apk add --no-cache git \
 && git clone --depth 1 --branch "$WG_GO_VERSION" https://git.zx2c4.com/wireguard-go /src \
 && cd /src && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /wireguard-go .

FROM alpine:3.20
RUN apk add --no-cache wireguard-tools-wg iptables iptables-legacy iproute2 python3
COPY --from=wggo /wireguard-go /usr/local/bin/wireguard-go
WORKDIR /app
COPY pagurus_wg.py ./
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
STOPSIGNAL SIGTERM
CMD ["python3", "-I", "/app/pagurus_wg.py"]
