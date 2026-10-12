FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependencies first, so code changes reuse this layer.
# gunicorn serves WSGI_APPLICATION (nexora_erp.wsgi) - it is not in requirements.txt.
COPY requirements.txt .
RUN pip install -r requirements.txt gunicorn==23.0.0

COPY . .

# BASE_DIR is nexora_erp/: Media_Files there is a PersistentVolume in Kubernetes,
# logs/ is written by LOGGING.
RUN useradd --uid 1000 --create-home appuser \
    && mkdir -p nexora_erp/Media_Files nexora_erp/logs nexora_erp/staticfiles \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 4000

# DJANGO_SETTINGS_MODULE must be set at runtime (wsgi.py defaults to a module that does not exist).
CMD ["gunicorn", "nexora_erp.wsgi:application", "--bind", "0.0.0.0:4000", "--workers", "3", "--timeout", "120"]
