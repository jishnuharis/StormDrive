FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends libmagic1 ffmpeg poppler-utils fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Run as an unprivileged user. Only /data is writable.
RUN useradd --create-home --uid 1000 stormdrive \
    && mkdir -p /data && chown stormdrive:stormdrive /data

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.lock ./
RUN pip install -r requirements.lock
COPY *.py miniapp_page.html miniapp_app.js miniapp_style.css pdf.min.mjs pdf.worker.min.mjs ./

# /data is where the database and backups live. Railway does not accept VOLUME in a Dockerfile:
# attach a Railway Volume at /data in the service settings instead.
ENV DB_PATH=/data/stormdrive.sqlite
USER stormdrive
CMD ["python", "main.py"]
