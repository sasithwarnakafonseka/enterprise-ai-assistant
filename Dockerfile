# One image, three services (api / mcp / ui) selected by command in docker-compose.
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY ui ./ui
COPY scripts ./scripts
COPY data/documents ./data/documents
COPY .streamlit ./.streamlit

# least privilege: non-root user, writable data dir only
RUN useradd --create-home --uid 10001 appuser && mkdir -p /app/data/index /app/state && chown -R appuser /app/data /app/state
USER appuser

EXPOSE 8000 8001 8501
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
