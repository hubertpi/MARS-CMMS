FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MARS_HOST=0.0.0.0 MARS_PORT=8787 MARS_DATA_DIR=/data
WORKDIR /opt/mars
RUN groupadd --system mars && useradd --system --gid mars --home-dir /nonexistent --shell /usr/sbin/nologin mars && mkdir /data && chown mars:mars /data
COPY server/ server/
COPY web/ web/
USER mars
VOLUME ["/data"]
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=4s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz',timeout=3).read()"]
CMD ["python", "server/mars.py"]
