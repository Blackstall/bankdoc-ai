# Deployment

## Render (free web service)

1. Fork or push the repository to GitHub.
2. In Render: **New → Blueprint**, select the repository. `render.yaml` creates one Docker web service, `bankdoc-ai`.
3. Wait for the build (about 5 minutes: Python dependencies and the OCR models).
4. Open the service URL. The health check is Streamlit's `/_stcore/health`.

What runs: Streamlit on `$PORT`, the API on `127.0.0.1:8000` in the same container, the lite engine, and
`LLM_PROVIDER=none`.

Free-tier behaviour:

* The service sleeps after about 15 minutes without traffic; the first request after that takes about a minute.
* `BANKDOC_STATE_DIR=/tmp/bankdoc-state`: history and corrections are lost when the instance restarts. For
  persistence, attach a disk (paid) and point `BANKDOC_STATE_DIR` at it.
* 512 MB RAM is enough for the lite engine (RapidOCR on ONNX Runtime) only with the OCR detector's input capped.
  Uncapped, OCR of one scanned page peaked at about 430 MB in the API process; with the UI alongside, the first
  deployment ran out of memory on a scanned sample and the container restarted. The image therefore sets
  `BANKDOC_OCR_DET_MAX=1280` (longest side given to the text detector; recognition still reads the full-resolution
  crops) and `MALLOC_ARENA_MAX=2`, which brought the measured OCR peak to roughly 280–390 MB. CI runs the container
  with `--memory=512m` and OCRs a scanned statement twice. The measured effect on accuracy is in
  [EVALUATION.md](EVALUATION.md#deployed-ocr-setting). Docling with PyTorch does not fit.
* The free instance has a fraction of one CPU. ONNX Runtime starts one thread per visible host core, and under the
  CPU quota those threads mostly wait. With that default, one scanned page took 146.7 s on Render; with one
  thread it took 41.0 s (same sample, same result). The image sets
  `BANKDOC_OCR_THREADS=1`, which gives identical results on all 30 dev and test scans. Scans are still slow on the
  free plan, so the UI says so (`BANKDOC_HOST_NOTE` in `render.yaml`). Digital PDFs are unaffected (about 1 s).

To enable LLM label mapping on Render, set `LLM_PROVIDER=openai`, `OPENAI_API_KEY` (as a secret) and optionally
`OPENAI_BASE_URL` / `OPENAI_MODEL` for any OpenAI-compatible API. Only short label snippets from the page are sent.

## Docker

```bash
docker build -t bankdoc-ai .
docker run -p 8501:8501 bankdoc-ai                                   # UI on http://localhost:8501
docker run -p 8501:8501 -e LLM_PROVIDER=ollama \
  -e OLLAMA_BASE_URL=http://host.docker.internal:11434 bankdoc-ai    # with a local Ollama
```

The image is `python:3.12-slim` with `libglib2.0-0` and `libgl1` (needed by OpenCV, which RapidOCR uses), runs
as a non-root user, and has a health check that calls both the UI and the API.

### Docling image

The default image leaves Docling out to stay small. To build one with it, add to the Dockerfile after the
requirements step:

```dockerfile
COPY requirements-docling.txt .
RUN pip install --no-cache-dir -r requirements-docling.txt --extra-index-url https://download.pytorch.org/whl/cpu
ENV BANKDOC_ENGINE=docling
```

Plan for roughly 2 GB of RAM and several seconds per page on CPU.

## Local development

```bash
pip install -r requirements-dev.txt
uvicorn api.main:app --port 8000 --reload
BANKDOC_API_URL=http://127.0.0.1:8000 streamlit run dashboard/app.py
pytest -q && ruff check .
```

## CI (`.github/workflows/ci.yml`)

| Job | What it proves |
|---|---|
| lint and tests | `ruff check .` and 58 pytest tests (parsing, rules, end-to-end extraction on committed PDFs, API, audit log, LLM mapping with a fake model, generator determinism) |
| rules-only evaluation reproduces | a fresh dev and test evaluation on Linux matches the committed results |
| docker end-to-end | the image builds and runs under a 512 MB memory limit, both processes become healthy, and `scripts/smoke_test.py` uploads an invoice, corrects a field, exports Excel and OCRs a scanned statement twice inside the container without it being killed |
