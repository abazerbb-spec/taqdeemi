# Taqdeemi · تقديمي — cloud image (Render / any Docker host)
# Created & Powered by Abazar Bakheet
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    TAQDEEMI_CLOUD=1 \
    TAQDEEMI_DATA=/data \
    PORT=10000

# OCR engine (English + Arabic) and fonts used by the Arabic-digit reader
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-ara tesseract-ocr-osd \
        fonts-dejavu-core fonts-freefont-ttf \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY . .
RUN mkdir -p /data

EXPOSE 10000
CMD ["python", "app.py"]
