# Pagurus Telefondienst: Asterisk mit eigenem SIP-Konto (Anrufbeantworter), Steuerprogramm in Python
FROM alpine:3.22
RUN apk add --no-cache asterisk python3 lame tzdata
WORKDIR /app
COPY pagurus_telefon.py bruecke.py ansage.wav ./
RUN chmod 755 bruecke.py
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
CMD ["python3", "-I", "/app/pagurus_telefon.py"]
