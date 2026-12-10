# llm-proxy (T6.2a S4b): the candidate's only route to the one Ollama server (D206, D242, ADR-0018).
# Build context = infra/gate-executor/llm-proxy:  docker build -t pruefstand-llm-proxy infra/gate-executor/llm-proxy
# Stdlib only (no third-party packages); plain Dockerfile syntax (the VM's docker has no buildx). Built on the VM from the
# private executor checkout at the synced tag, never from a PR (T6.2a S10).
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS base
# Debian security fixes the pinned base digest does not carry yet (trivy HIGH: CVE-2025-6020 libpam, libzstd1, zlib1g;
# D1321). Exact bookworm-security versions; drop this layer once a base digest ships them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade \
        libpam-modules=1.5.2-6+deb12u3 libpam-modules-bin=1.5.2-6+deb12u3 \
        libpam-runtime=1.5.2-6+deb12u3 libpam0g=1.5.2-6+deb12u3 \
        libzstd1=1.5.4+dfsg2-5+deb12u1 zlib1g=1:1.2.13.dfsg-1+deb12u1 \
    && rm -rf /var/lib/apt/lists/*

FROM base AS builder
WORKDIR /app
COPY llm_proxy.py llm_proxy_policy.py llm_proxy_json.py llm_proxy_server.py ./
RUN python -m py_compile llm_proxy.py llm_proxy_policy.py llm_proxy_json.py llm_proxy_server.py

FROM base AS runtime
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent app
COPY --from=builder /app/llm_proxy.py /app/llm_proxy_policy.py /app/llm_proxy_json.py \
    /app/llm_proxy_server.py /app/
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.source="https://github.com/dheena18/pruefstand" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LLM_PROXY_UPSTREAM=http://172.17.0.1:11434
WORKDIR /app
USER 10001
EXPOSE 11500
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:11500/health', timeout=2).status==200 else 1)"]
ENTRYPOINT ["python", "/app/llm_proxy.py"]
