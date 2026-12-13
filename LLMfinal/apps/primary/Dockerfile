# Official Docker Library multi-platform manifest verified via registry HEAD.
FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.lock /tmp/requirements.lock
RUN python -m pip install --no-cache-dir --no-compile --require-hashes --only-binary=:all: -r /tmp/requirements.lock \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app

COPY apps/__init__.py /app/apps/__init__.py
COPY apps/primary/__init__.py apps/primary/app.py apps/primary/settings.py apps/primary/service.py /app/apps/primary/
COPY packages/contracts/*.py /app/packages/contracts/
COPY evidence/dev_a/catalog.json /app/evidence/dev_a/catalog.json
COPY evidence/dev_b/catalog.json /app/evidence/dev_b/catalog.json

USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "apps.primary.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers"]
