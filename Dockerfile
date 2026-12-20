# syntax=docker/dockerfile:1
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Non-root user for least-privilege runtime (C49, C89)
RUN groupadd --gid 10001 machina && \
    useradd --uid 10001 --gid machina --shell /usr/sbin/nologin --create-home machina

WORKDIR /app

COPY pyproject.toml README.md requirements.lock ./
COPY src ./src
COPY app ./app
COPY schemas ./schemas
COPY configs ./configs

# Install core runtime dependencies (CPU PyTorch index; note pip does not use uv's index-strategy flag)
RUN pip install --upgrade pip && \
    pip install --extra-index-url https://download.pytorch.org/whl/cpu \
        numpy pandas scipy scikit-learn pydantic pyyaml httpx fastapi uvicorn streamlit \
        "torch>=2.4,<3.0" && \
    pip install --no-deps -e . && \
    chown -R machina:machina /app

USER machina

EXPOSE 8000 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "machinasense.serving.entrypoint:app", "--host", "0.0.0.0", "--port", "8000"]
