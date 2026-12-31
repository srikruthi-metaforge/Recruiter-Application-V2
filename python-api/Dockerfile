# syntax=docker/dockerfile:1

FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PYTHON_API_PORT=8000

# System deps: Tesseract OCR (for scanned PDFs/images), antiword (for legacy .doc) + runtime libs
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    antiword \
    libgl1 \
    libglib2.0-0 \
    curl \
 && rm -rf /var/lib/apt/lists/*

# Install unified Python API deps + vendor automation deps
COPY requirements.txt ./requirements.txt
COPY services/vendor_automation/requirements.txt ./vendor_requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir --prefer-binary -r requirements.txt -r vendor_requirements.txt

COPY . .

RUN mkdir -p /app/services/vendor_automation/data/resumes /app/data

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
