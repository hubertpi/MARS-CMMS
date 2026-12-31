FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MARS_HOST=0.0.0.0 MARS_PORT=8787 MARS_DATA_DIR=/data MARS_DEPLOYMENT=standalone
WORKDIR /opt/mars
RUN test -f /usr/share/zoneinfo/America/Chicago || (apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*)
RUN groupadd --system --gid 10001 mars && useradd --system --uid 10001 --gid mars --home-dir /nonexistent --shell /usr/sbin/nologin mars && mkdir /data && chown mars:mars /data
COPY server/ server/
COPY web/ web/
LABEL io.hass.name="MARS CMMS" io.hass.description="Local maintenance and asset management" io.hass.type="addon" io.hass.version="0.12.1" org.opencontainers.image.source="https://github.com/hubertpi/MARS-CMMS"
VOLUME ["/data"]
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=4s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz',timeout=3).read()"]
CMD ["python", "server/launch.py"]
