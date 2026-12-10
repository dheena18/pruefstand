# Prüfstand GitHub Action image (T1.12 S1), from the T0.3 template infra/docker/python-uv.Dockerfile.
# BUILD CONTEXT = the repository root, not action/:
#   docker build -f action/Dockerfile --build-arg GIT_SHA="$(git rev-parse HEAD)" -t pruefstand-action .
# GitHub builds `image: Dockerfile` of a `uses: ./action` step with action/ as the context, which cannot see
# packages/. Until T9.1b publishes the image and action.yml points at it, workflows build it from the root
# and run it with `docker run` (action-selftest.yml). Plain Dockerfile syntax only (no BuildKit needed).
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS base
# Debian security fixes newer than the pinned base digest (trivy HIGH gate, D1321): upgrade at build time.
# Unpinned on purpose: bookworm-security serves only its latest version, so exact pins break at the next DSA.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

FROM ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 AS uv

FROM base AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY apps apps
RUN uv sync --frozen --no-dev --no-editable --package pruefstand

FROM base AS runtime
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent app
COPY --from=builder /app/.venv /app/.venv
COPY action/entrypoint.py /app/action/entrypoint.py
# GIT_SHA changes on every commit: declared after the expensive layers so it never invalidates them.
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.source="https://github.com/dheena18/pruefstand" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.licenses="MIT"
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    GIT_SHA=${GIT_SHA}
# One-shot container, not a service: there is nothing to probe.
HEALTHCHECK NONE
# The workspace mount must be writable for this uid; run with --user "$(id -u):$(id -g)" when it is not.
USER 10001
ENTRYPOINT ["python", "/app/action/entrypoint.py"]
