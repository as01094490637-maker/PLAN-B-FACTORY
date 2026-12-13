# Trusted runtime only; candidate sources enter solely through a verified read-only mount.
FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN groupadd --gid 10001 worker \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin worker
COPY requirements.lock /tmp/requirements.lock
RUN python -m pip install --no-cache-dir --no-compile --require-hashes --only-binary=:all: -r /tmp/requirements.lock

# Install the small, explicitly selected trusted package tree on the isolated interpreter path.
COPY apps/__init__.py /usr/local/lib/python3.12/site-packages/apps/__init__.py
COPY apps/generated_runtime/__init__.py apps/generated_runtime/contracts.py apps/generated_runtime/worker.py apps/generated_runtime/rendering.py apps/generated_runtime/validation_result.py /usr/local/lib/python3.12/site-packages/apps/generated_runtime/
COPY apps/runner/__init__.py apps/runner/contracts.py /usr/local/lib/python3.12/site-packages/apps/runner/
COPY packages/contracts/*.py /usr/local/lib/python3.12/site-packages/packages/contracts/
COPY packages/security/__init__.py packages/security/policy.py packages/security/html_policy.py /usr/local/lib/python3.12/site-packages/packages/security/

WORKDIR /
USER 10001:10001
ENTRYPOINT ["python", "-I", "-B", "-u", "-m", "apps.generated_runtime.worker"]
