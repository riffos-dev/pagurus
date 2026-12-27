FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt requirements-vision.txt requirements-tuya.txt requirements-riffsdr.txt ./
RUN pip install --no-cache-dir -r requirements.txt
# Erkennung (Gesichter/QR/Kennzeichen) – abschaltbar mit  VISION=0  in der .env (kleineres Image)
ARG VISION=1
RUN if [ "$VISION" = "1" ]; then pip install --no-cache-dir -r requirements-vision.txt; fi
# Add-on Tuya (Tuya-BLE-Gateway) – nur mit  TUYA=1  in der .env
ARG TUYA=0
RUN if [ "$TUYA" = "1" ]; then pip install --no-cache-dir -r requirements-tuya.txt; fi
# Plugin RiffSDR (Kurzwelle fuer die TV-App) – nur mit  RIFFSDR=1  in der .env
ARG RIFFSDR=0
RUN if [ "$RIFFSDR" = "1" ]; then pip install --no-cache-dir -r requirements-riffsdr.txt; fi
# Plugin RiffStream (Videos als Fernsehprogramm) – nur mit  RIFFSTREAM=1  in der .env
ARG RIFFSTREAM=0
RUN if [ "$RIFFSTREAM" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*; fi
# Funkfuehler (Wetterstationen, Thermometer 433/868 MHz): rtl_433 dekodiert die Telegramme – aus mit  RTL433=0
ARG RTL433=1
RUN if [ "$RTL433" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends rtl-433 \
    && rm -rf /var/lib/apt/lists/*; fi
# TV-Begruessung (Plugin TVGRUSS): Fernseher per ADB ein-/ausschalten (klein, immer im Image)
RUN apt-get update && apt-get install -y --no-install-recommends adb && rm -rf /var/lib/apt/lists/*
COPY *.py version.json laender.json ./
COPY static ./static
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["uvicorn", "pagurus_cloud:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
