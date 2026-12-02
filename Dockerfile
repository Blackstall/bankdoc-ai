# BankDoc AI: extraction API (internal, port 8000) + Streamlit review UI (public, $PORT) in one image.
# Lite engine only (no PyTorch), so it fits a 512 MB free instance. For the Docling engine see docs/DEPLOYMENT.md.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8501 \
    BANKDOC_ENGINE=lite \
    BANKDOC_API_URL=http://127.0.0.1:8000 \
    BANKDOC_STATE_DIR=/tmp/bankdoc-state \
    BANKDOC_OCR_DET_MAX=1280 \
    BANKDOC_OCR_THREADS=1 \
    MALLOC_ARENA_MAX=2 \
    LLM_PROVIDER=auto

# OpenCV (pulled in by RapidOCR) needs these shared libraries even in headless mode.
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgl1 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bankdoc/ bankdoc/
# Load the OCR models once at build time so the first scanned upload does not wait for a download.
RUN python -c "from bankdoc.engines import _ocr; _ocr()" && chmod -R a+rX /usr/local/lib/python3.12/site-packages/rapidocr

COPY api/ api/
COPY dashboard/ dashboard/
COPY samples/ samples/
COPY eval/results/ eval/results/
COPY .streamlit/ .streamlit/
COPY start.sh .

RUN useradd -m -u 1000 appuser && mkdir -p /tmp/bankdoc-state && chown -R appuser /tmp/bankdoc-state && chmod +x start.sh
USER appuser

EXPOSE 8501 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD python -c "import os,urllib.request as u; u.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8501\")}/_stcore/health'); u.urlopen('http://127.0.0.1:8000/api/health')" || exit 1

CMD ["./start.sh"]
