FROM python:3.12-slim
WORKDIR /app
COPY pagurus_dhcp.py ./
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
CMD ["python", "-I", "pagurus_dhcp.py"]
