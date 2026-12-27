FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends libmagic1 ffmpeg poppler-utils fonts-dejavu-core && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY config.py store.py paths.py migrate.py media.py mtproto.py disk_report.py views.py cards.py archive.py handlers.py uploadq.py main.py ./

ENV DB_PATH=/data/stormdrive.sqlite
CMD ["python", "main.py"]
