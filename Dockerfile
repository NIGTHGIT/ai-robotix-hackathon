# Build the static interface once and serve it from the Python application.
FROM node:24-bookworm-slim AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libgomp1 tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY --from=frontend-build /build/frontend/dist/ ./frontend/dist/
COPY README.md RUN_DETAILS.md ./

RUN useradd --system --uid 10001 --create-home paperaudit \
    && mkdir -p /app/outputs /app/uploads \
    && chown -R paperaudit:paperaudit /app

USER paperaudit
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/status', timeout=3)" || exit 1

CMD ["python", "src/web.py", "--host", "0.0.0.0", "--port", "8765", "--out", "/app/outputs"]
