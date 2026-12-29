FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends libmagic1 ffmpeg poppler-utils fonts-dejavu-core gosu \
    && rm -rf /var/lib/apt/lists/*

# Unprivileged user. entrypoint.sh fixes /data ownership at startup, then switches to this user.
RUN useradd --create-home --uid 1000 stormdrive && mkdir -p /data

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.lock ./
RUN pip install -r requirements.lock
COPY *.py miniapp_page.html miniapp_style.css pdf.min.mjs pdf.worker.min.mjs preview.png sw.js ./
COPY web ./web
COPY miniapp_js ./miniapp_js
COPY fonts ./fonts

# /data is where the database and backups live. Railway does not accept VOLUME in a Dockerfile:
# attach a Railway Volume at /data in the service settings instead.
ENV DB_PATH=/data/stormdrive.sqlite
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["entrypoint.sh"]
CMD ["python", "main.py"]
