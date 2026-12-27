FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends libmagic1 ffmpeg poppler-utils fonts-dejavu-core && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py miniapp_page.html miniapp_app.js miniapp_style.css pdf.min.mjs pdf.worker.min.mjs ./

ENV DB_PATH=/data/stormdrive.sqlite
CMD ["python", "main.py"]
