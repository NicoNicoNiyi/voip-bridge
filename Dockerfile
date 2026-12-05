FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY common.py ip_phone.py line.py pstnxsip.py dial.wav ringback.wav ./
STOPSIGNAL SIGINT
CMD ["python", "-u", "pstnxsip.py"]
