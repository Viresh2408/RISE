# syntax=docker/dockerfile:1.7
# RISE API (FastAPI) image.  Build context MUST be the repo root:
#   docker build -f apps/api/Dockerfile -t rise-api .
# apps/api imports apps.agents (orchestrator graph) in-process, so both app
# trees plus the shared rise-core packages, prompts, and OPA policies ship here.

# --- Builder: resolve + install main deps into an in-project venv ---
FROM python:3.12-slim AS builder
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    POETRY_VERSION=2.4.1 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=1 \
    PIP_DEFAULT_TIMEOUT=300 \
    PIP_RETRIES=10
RUN pip install --no-cache-dir "poetry==${POETRY_VERSION}"
WORKDIR /app
# rise-core is an editable path dependency (develop=true): its source must be
# present before `poetry install`, so copy it alongside the lockfile.
COPY pyproject.toml poetry.lock ./
COPY packages/rise-core/ packages/rise-core/
RUN poetry install --only main --no-root
# Semgrep MUST NOT be pip-installed into the app venv: its dependency set
# (uvicorn/starlette/pyjwt/...) conflicts with and would silently downgrade
# RISE's pinned versions (observed in build logs). Give it a dedicated venv
# at the same absolute path in the runtime image; its console script's
# shebang keeps working after the copy. Pinned to the CI gate's version.
RUN python -m venv /opt/semgrep-venv \
 && /opt/semgrep-venv/bin/pip install --no-cache-dir "semgrep==1.181.0" \
 && /opt/semgrep-venv/bin/semgrep --version

# --- External scanners: gitleaks / trivy / osv-scanner (pinned + verified) ---
# Without these binaries the deployed image silently ran builtin-only scans
# while reporting "completed". Versions match .github/workflows/security-scan.yml
# (gitleaks 8.30.1, osv-scanner 2.7.0); each download is verified against the
# publisher's own checksum file before install. Unsupported arches fail loudly.
FROM debian:bookworm-slim AS scanners
ARG TARGETARCH
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates tar \
 && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) GL_ARCH=x64 ;; \
      arm64) GL_ARCH=arm64 ;; \
      *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    cd /tmp; \
    GL="gitleaks_8.30.1_linux_${GL_ARCH}.tar.gz"; \
    curl -fsSL --retry 3 -o "$GL" "https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/$GL"; \
    curl -fsSL --retry 3 -o gl_checksums.txt "https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_checksums.txt"; \
    grep " ${GL}$" gl_checksums.txt | sha256sum -c -; \
    tar -xzf "$GL" -C /usr/local/bin gitleaks; \
    chmod +x /usr/local/bin/gitleaks; \
    gitleaks version
RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) TV_ARCH=64bit ;; \
      arm64) TV_ARCH=ARM64 ;; \
      *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    cd /tmp; \
    TV="trivy_0.76.0_Linux-${TV_ARCH}.tar.gz"; \
    curl -fsSL --retry 3 -o "$TV" "https://github.com/aquasecurity/trivy/releases/download/v0.76.0/$TV"; \
    curl -fsSL --retry 3 -o tv_checksums.txt "https://github.com/aquasecurity/trivy/releases/download/v0.76.0/trivy_0.76.0_checksums.txt"; \
    grep " ${TV}$" tv_checksums.txt | sha256sum -c -; \
    tar -xzf "$TV" -C /usr/local/bin trivy; \
    chmod +x /usr/local/bin/trivy; \
    trivy --version
RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) OSV_ARCH=amd64 ;; \
      arm64) OSV_ARCH=arm64 ;; \
      *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    cd /tmp; \
    OSV="osv-scanner_linux_${OSV_ARCH}"; \
    curl -fsSL --retry 3 -o "$OSV" "https://github.com/google/osv-scanner/releases/download/v2.7.0/$OSV"; \
    curl -fsSL --retry 3 -o osv_checksums.txt "https://github.com/google/osv-scanner/releases/download/v2.7.0/osv-scanner_SHA256SUMS"; \
    grep " ${OSV}$" osv_checksums.txt | sha256sum -c -; \
    mv "$OSV" /usr/local/bin/osv-scanner; \
    chmod +x /usr/local/bin/osv-scanner; \
    osv-scanner --version

# --- Runtime ---
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/rise \
    PATH="/app/.venv/bin:/opt/semgrep-venv/bin:$PATH" \
    PYTHONPATH="/app:/app/packages/rise-core"
WORKDIR /app
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin rise
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /opt/semgrep-venv /opt/semgrep-venv
COPY --from=scanners /usr/local/bin/gitleaks /usr/local/bin/trivy /usr/local/bin/osv-scanner /usr/local/bin/
COPY packages/ packages/
COPY apps/api/ apps/api/
COPY apps/agents/ apps/agents/
COPY prompts/ prompts/
COPY policies/ policies/
COPY alembic.ini ./
USER rise
EXPOSE 8000
# Liveness only depends on the process (readiness -> /readyz checks pg/redis/qdrant).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=3).status==200 else 1)"
CMD ["uvicorn", "apps.api.src.main:app", "--host", "0.0.0.0", "--port", "8000"]
