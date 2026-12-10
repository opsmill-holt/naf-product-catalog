# One image with the whole catalog web app, for the public sandbox (generic-app driver, port 8080).
# It holds the built React app and the Python service, which answers for the page and for /api.
# Build from this folder: docker build -t naf-product-catalog frontend
#
# The service signs in with INFRAHUB_USERNAME and INFRAHUB_PASSWORD, or with INFRAHUB_API_TOKEN, and reads
# INFRAHUB_ADDRESS. No credential is stored in the image. The stack review stays off unless ANTHROPIC_API_KEY is set.
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

WORKDIR /app
COPY api/pyproject.toml api/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY api/catalog_web ./catalog_web
COPY api/skill_home ./skill_home
COPY --from=web /web/dist ./web

RUN useradd --system --no-create-home catalog
USER catalog

ENV WEB_DIST=/app/web \
    PATH="/app/.venv/bin:$PATH" \
    UVICORN_HOST=0.0.0.0
EXPOSE 8080
# Uvicorn listens on the address in UVICORN_HOST: IPv4 by default. The public sandbox cluster gives each pod only an
# IPv6 address, so the sandbox sets UVICORN_HOST to :: (see frontend/README.md).
# Uvicorn trusts the forwarded address (X-Forwarded-For) only from the addresses in FORWARDED_ALLOW_IPS, by default
# 127.0.0.1 and ::1. The service counts submissions per visitor address, so until a deployment lists the address of its
# ingress there, every visitor counts as the ingress address, and the limit per address then applies to all of them
# together (see frontend/README.md).
CMD [".venv/bin/uvicorn", "catalog_web.main:app", "--port", "8080", "--proxy-headers"]
