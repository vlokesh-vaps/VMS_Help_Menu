FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Kolkata

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app app

COPY requirements.txt .
RUN pip install --retries 10 --timeout 120 -r requirements.txt

COPY . .

RUN mkdir -p /app/data/chroma_db /app/data/cache /app/data/logs /app/data/knowledge_base_sources \
    && chown -R app:app /app

USER app

EXPOSE 5009

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5009/api/health', timeout=3).read()"

# Keep one process so in-memory sessions and runtime Control Center changes stay consistent.
CMD ["uvicorn", "src.api.app:app", "--host", "0.0.0.0", "--port", "5009", "--workers", "1", "--proxy-headers"]
